"""HTTP server: one small JSON API, static browser files, and the audio relay.

The browser never receives a YouTube URL. It asks for `/api/stream/<videoId>`
and the server resolves, renews and relays the bytes, including Range requests
so seeking works. All routes are local-first: loopback by default, no uploads,
no arbitrary URL fetching, and IDs are checked before they are used.
"""

from __future__ import annotations

import copy
import json
import re
import ssl
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .accounts import AccountManager
from .audio import VIDEO_ID_RE, AudioChain, AudioError, UrllibTransport
from .config import Config
from .downloads import DownloadManager
from .ytmusic import YTMusicService, UpstreamError

ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,128}$")
PARAMS_RE = re.compile(r"^[A-Za-z0-9_=-]{2,256}$")
MAX_BODY = 2 * 1024 * 1024
STREAM_CHUNK = 64 * 1024

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def valid_id(value: str | None, label: str = "id") -> str:
    if not value or not ID_RE.fullmatch(value):
        raise ApiError(400, f"invalid {label}")
    return value


class Application:
    def __init__(
        self,
        config: Config | None = None,
        *,
        yt: Any = None,
        audio: Any = None,
        accounts: AccountManager | None = None,
    ):
        self.config = config or Config()
        self.accounts = accounts or AccountManager(self.config.data_dir)
        self.downloads = DownloadManager(self.accounts.root)
        self.yt = yt or YTMusicService(country=self.config.country, language=self.config.language)
        self.audio = audio or AudioChain(cache_seconds=self.config.stream_cache_seconds)

    # ── Home combines YouTube Music shelves with local data ──────────────────
    def home(self, account_id: str | None = None) -> dict[str, Any]:
        upstream_error = None
        try:
            yt_home = self.yt.home()
        except UpstreamError as exc:
            yt_home = {"moods": [], "shelves": []}
            upstream_error = str(exc)
        except Exception as exc:  # A broken response should not hide the local library.
            yt_home = {"moods": [], "shelves": []}
            upstream_error = "YouTube Music returned an unexpected answer"
            print(f"[home] {exc!r}", file=sys.stderr)
        resolved = self.accounts.resolve(account_id)
        state = self.accounts.store_for(resolved).snapshot()
        playlists = [_playlist_summary(p) for p in state["playlists"]]
        payload = {
            "moods": yt_home.get("moods", []),
            "shelves": yt_home.get("shelves", []),
            "recent": state["recent"][:12],
            "playlists": playlists,
            "likedCount": len(state["liked"]),
            "savedAlbums": state["savedAlbums"][:10],
            "savedArtists": state["savedArtists"][:10],
            "recentSearches": state["recentSearches"],
        }
        if upstream_error:
            payload["upstreamError"] = upstream_error
        return payload


def _playlist_summary(playlist: dict[str, Any]) -> dict[str, Any]:
    summary = {k: copy.deepcopy(v) for k, v in playlist.items() if k != "tracks"}
    summary["trackCount"] = len(playlist.get("tracks") or [])
    thumb = summary.get("thumbnail") or ""
    if not thumb and playlist.get("tracks"):
        thumb = playlist["tracks"][0].get("thumbnail") or ""
    summary["thumbnail"] = summary["thumbnailUrl"] = thumb
    return summary


class MusifyHandler(BaseHTTPRequestHandler):
    server_version = f"Musify/{__version__}"
    app: Application  # set by make_handler

    # ── Low-level replies ────────────────────────────────────────────────────
    def log_message(self, fmt: str, *args: Any) -> None:  # keep terminal output compact
        if self.path.startswith("/api/stream/"):
            return
        sys.stderr.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError as exc:
            raise ApiError(400, "invalid Content-Length") from exc
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ApiError(413, "request body is too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ApiError(400, "invalid JSON body") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "JSON body must be an object")
        return data

    @staticmethod
    def _q(query: dict[str, list[str]], name: str, default: str = "") -> str:
        values = query.get(name)
        return values[0] if values else default

    def _requested_account(self) -> str | None:
        """The account sent by the browser (header), or None for the default."""
        value = (self.headers.get("X-Musify-Account") or "").strip()
        return value or None

    def _library(self) -> tuple[str, Any]:
        """Resolve the request's account and return (account id, its LibraryStore)."""
        try:
            account_id = self.app.accounts.resolve(self._requested_account())
            return account_id, self.app.accounts.store_for(account_id)
        except KeyError as exc:
            raise ApiError(404, "account not found") from exc

    # ── Dispatch ─────────────────────────────────────────────────────────────
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        try:
            parsed = urlparse(self.path)
            parts = [unquote(part) for part in parsed.path.split("/") if part]
            query = parse_qs(parsed.query, keep_blank_values=True)
            if parts and parts[0] == "api":
                self._api(method, parts[1:], query)
            elif method == "GET":
                self._static(parsed.path)
            else:
                raise ApiError(405, "method not allowed")
        except ApiError as exc:
            self._error(exc.status, exc.message)
        except UpstreamError as exc:
            self._error(502, str(exc))
        except AudioError as exc:
            self._error(502, str(exc))
        except KeyError as exc:
            message = str(exc.args[0]) if exc.args else "not found"
            self._error(404, message)
        except ValueError as exc:
            self._error(400, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc(file=sys.stderr)
            try:
                self._error(500, "internal server error")
            except Exception:
                pass

    # ── Static files ─────────────────────────────────────────────────────────
    def _static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            relative = "index.html"
        elif path.startswith("/static/"):
            relative = path[len("/static/") :]
        elif path == "/favicon.ico":
            relative = "favicon.svg"
        else:
            raise ApiError(404, "not found")
        root = self.app.config.static_dir.resolve()
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ApiError(404, "not found") from exc
        if not candidate.is_file():
            raise ApiError(404, "not found")
        try:
            body = candidate.read_bytes()
        except OSError as exc:
            raise ApiError(404, "not found") from exc
        mime = MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
        extra = {"Cache-Control": "no-cache"}
        if relative == "sw.js":
            # The worker lives in /static/ but must control the whole app scope.
            extra["Service-Worker-Allowed"] = "/"
        self._send(200, body, mime, extra)

    # ── API ──────────────────────────────────────────────────────────────────
    def _api(self, method: str, parts: list[str], query: dict[str, list[str]]) -> None:
        app = self.app
        if not parts:
            raise ApiError(404, "not found")
        head = parts[0]

        # Health
        if head == "health" and method == "GET" and len(parts) == 1:
            self._json(200, {"ok": True, "app": "Musify", "version": __version__, "catalogue": "YouTube Music"})
            return

        # Family profiles (accounts). These do not need an account header.
        if head == "accounts":
            if len(parts) == 1 and method == "GET":
                payload = app.accounts.payload()
                payload["downloads"] = True
                self._json(200, payload)
                return
            if len(parts) == 1 and method == "POST":
                account = app.accounts.create(self._body().get("name"))
                payload = app.accounts.payload()
                payload["account"] = account
                self._json(201, payload)
                return
            if len(parts) == 2:
                account_id = valid_id(parts[1], "account id")
                if method == "PUT":
                    account = app.accounts.rename(account_id, self._body().get("name"))
                    payload = app.accounts.payload()
                    payload["account"] = account
                    self._json(200, payload)
                    return
                if method == "DELETE":
                    app.accounts.delete(account_id)
                    self._json(200, app.accounts.payload())
                    return
            raise ApiError(404, "not found")

        # Catalogue
        if head == "home" and method == "GET" and len(parts) == 1:
            account_id, _store = self._library()
            self._json(200, app.home(account_id))
            return
        if head == "search" and method == "GET" and len(parts) == 1:
            self._json(200, app.yt.search(self._q(query, "q"), self._q(query, "filter", "all")))
            return
        if head == "suggestions" and method == "GET" and len(parts) == 1:
            self._json(200, {"suggestions": app.yt.suggestions(self._q(query, "q"))})
            return
        if head == "browse" and method == "GET" and len(parts) == 1:
            params = self._q(query, "params")
            if not PARAMS_RE.fullmatch(params):
                raise ApiError(400, "invalid category")
            self._json(200, app.yt.browse(params, self._q(query, "title")))
            return
        if head == "album" and method == "GET" and len(parts) == 2:
            self._json(200, app.yt.album(valid_id(parts[1], "album id")))
            return
        if head == "artist" and method == "GET" and len(parts) == 2:
            self._json(200, app.yt.artist(valid_id(parts[1], "artist id")))
            return
        if head == "yt" and len(parts) == 3 and parts[1] == "playlist" and method == "GET":
            self._json(200, app.yt.playlist(valid_id(parts[2], "playlist id")))
            return
        if head == "radio" and method == "GET" and len(parts) == 2:
            self._json(200, app.yt.radio(valid_id(parts[1], "video id")))
            return
        if head == "lyrics" and method == "GET" and len(parts) == 2:
            self._json(200, app.yt.lyrics(valid_id(parts[1], "video id")))
            return

        # Audio relay
        if head == "stream" and method == "GET" and len(parts) == 2:
            video_id = parts[1]
            if not VIDEO_ID_RE.fullmatch(video_id):
                raise ApiError(400, "invalid video id")
            self._stream(video_id, query)
            return

        # Local library
        if head == "library":
            account_id, store = self._library()
            if len(parts) == 1 and method == "GET":
                self._json(200, store.snapshot())
                return
            if len(parts) == 2 and parts[1] == "search" and method == "GET":
                self._json(200, store.search_library(self._q(query, "q")))
                return
            if len(parts) == 2 and parts[1] == "like" and method == "POST":
                state, active = store.toggle_like(self._body().get("track"))
                self._json(200, {"library": state, "liked": active})
                return
            if len(parts) == 2 and parts[1] == "albums" and method == "POST":
                state, active = store.toggle_album(self._body().get("album"))
                self._json(200, {"library": state, "saved": active})
                return
            if len(parts) == 2 and parts[1] == "artists" and method == "POST":
                state, active = store.toggle_artist(self._body().get("artist"))
                self._json(200, {"library": state, "saved": active})
                return
            if len(parts) == 2 and parts[1] == "recent" and method == "POST":
                body = self._body()
                store.add_recent(body.get("track"), body.get("context"))
                state = store.snapshot()
                self._json(200, {"recent": state["recent"], "recentSearches": state["recentSearches"]})
                return
            if len(parts) == 2 and parts[1] == "playlists" and method == "POST":
                body = self._body()
                playlist = store.create_playlist(
                    body.get("name"), body.get("description", ""), body.get("track")
                )
                self._json(201, {"playlist": playlist, "library": store.snapshot()})
                return
            if len(parts) >= 3 and parts[1] == "playlists":
                playlist_id = valid_id(parts[2], "playlist id")
                if len(parts) == 3 and method == "PUT":
                    body = self._body()
                    playlist = store.update_playlist(
                        playlist_id, body.get("name"), body.get("description")
                    )
                    self._json(200, {"playlist": playlist, "library": store.snapshot()})
                    return
                if len(parts) == 3 and method == "DELETE":
                    store.delete_playlist(playlist_id)
                    self._json(200, {"library": store.snapshot()})
                    return
                if len(parts) == 4 and parts[3] == "tracks" and method == "POST":
                    body = self._body()
                    playlist = store.add_to_playlist(playlist_id, body.get("track"), body.get("position"))
                    self._json(200, {"playlist": playlist, "library": store.snapshot()})
                    return
                if len(parts) == 4 and parts[3] == "remove" and method == "POST":
                    body = self._body()
                    playlist = store.remove_from_playlist(playlist_id, body.get("video_id"), body.get("index"))
                    self._json(200, {"playlist": playlist, "library": store.snapshot()})
                    return
                if len(parts) == 4 and parts[3] == "reorder" and method == "POST":
                    body = self._body()
                    playlist = store.reorder_playlist(playlist_id, body.get("from"), body.get("to"))
                    self._json(200, {"playlist": playlist, "library": store.snapshot()})
                    return

        # Offline downloads for one account
        if head == "downloads":
            account_id, _store = self._library()
            if len(parts) == 1 and method == "GET":
                self._json(200, {"downloads": app.downloads.list(account_id)})
                return
            if len(parts) == 2 and method == "POST":
                video_id = parts[1]
                if not VIDEO_ID_RE.fullmatch(video_id):
                    raise ApiError(400, "invalid video id")
                body = self._body()
                track_payload = body.get("track")
                if isinstance(track_payload, dict) and track_payload.get("id") not in (None, video_id):
                    raise ApiError(400, "video id does not match the track")
                track = app.downloads.download(account_id, track_payload, app.audio)
                self._json(200, {"download": track, "downloads": app.downloads.list(account_id)})
                return
            if len(parts) == 2 and method == "DELETE":
                video_id = parts[1]
                if not VIDEO_ID_RE.fullmatch(video_id):
                    raise ApiError(400, "invalid video id")
                removed = app.downloads.delete(account_id, video_id)
                self._json(200, {"removed": removed, "downloads": app.downloads.list(account_id)})
                return
            raise ApiError(404, "not found")

        # Recent searches
        if head == "search" and len(parts) == 2 and parts[1] == "recent":
            _account, store = self._library()
            if method == "POST":
                searches = store.add_recent_search(self._body().get("query"))
                self._json(200, {"recentSearches": searches})
                return
            if method == "DELETE":
                store.clear_recent_searches()
                self._json(200, {"recentSearches": []})
                return

        # Player snapshot
        if head == "state" and len(parts) == 1:
            _account, store = self._library()
            if method == "GET":
                self._json(200, store.get_player())
                return
            if method in ("PUT", "POST"):
                self._json(200, store.save_player(self._body()))
                return

        raise ApiError(404, "not found")

    # ── Audio relay ──────────────────────────────────────────────────────────
    def _stream(self, video_id: str, query: dict[str, list[str]]) -> None:
        range_header = self.headers.get("Range")
        # An <audio> tag cannot send custom headers, so the stream URL carries
        # ?account=<id>. Downloaded songs are served from disk first, which is
        # also what makes offline playback work.
        account = (self._q(query, "account") or self._requested_account() or "").strip()
        if account and self.app.accounts.exists(account):
            local = self.app.downloads.local_file(account, video_id)
            if local is not None:
                self._stream_file(local["path"], local["mimeType"], local["size"], range_header)
                return
        stream = self.app.audio.resolve(video_id)
        upstream = self.app.audio.open_upstream(stream, range_header)
        try:
            length = upstream.headers.get("content-length")
            self.send_response(upstream.status)
            self.send_header("Content-Type", upstream.headers.get("content-type") or stream.mime_type)
            if length:
                self.send_header("Content-Length", length)
            if upstream.headers.get("content-range"):
                self.send_header("Content-Range", upstream.headers["content-range"])
            self.send_header("Accept-Ranges", upstream.headers.get("accept-ranges") or "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if self.command == "HEAD":
                return
            while True:
                chunk = upstream.read(STREAM_CHUNK)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break
        finally:
            upstream.close()

    def _stream_file(self, path: Path, mime_type: str, size: int, range_header: str | None) -> None:
        """Serve a downloaded audio file with HTTP Range support."""
        start, end = 0, max(0, size - 1)
        status = 200
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not match or not (match.group(1) or match.group(2)):
                self._range_not_satisfiable(size)
                return
            try:
                if match.group(1):
                    start = int(match.group(1))
                    end = int(match.group(2)) if match.group(2) else size - 1
                else:
                    suffix = int(match.group(2))
                    start = max(0, size - suffix)
                    end = size - 1
            except ValueError:
                self._range_not_satisfiable(size)
                return
            if size <= 0 or start >= size or end < start:
                self._range_not_satisfiable(size)
                return
            end = min(end, size - 1)
            status = 206
        length = max(0, end - start + 1) if size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", mime_type or "audio/mp4")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command == "HEAD" or length <= 0:
            return
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(STREAM_CHUNK, remaining))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        break
                    remaining -= len(chunk)
        except OSError:
            pass

    def _range_not_satisfiable(self, size: int) -> None:
        self.send_response(416)
        self.send_header("Content-Range", f"bytes */{size}")
        self.send_header("Content-Length", "0")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True


def make_handler(app: Application) -> type[MusifyHandler]:
    return type("BoundMusifyHandler", (MusifyHandler,), {"app": app})


def create_server(config: Config | None = None, app: Application | None = None) -> ThreadingHTTPServer:
    config = config or Config()
    application = app or Application(config)
    server = ThreadingHTTPServer((config.host, config.port), make_handler(application))
    server.daemon_threads = True
    if config.certfile and config.keyfile:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile=str(config.certfile), keyfile=str(config.keyfile))
        server.socket = context.wrap_socket(server.socket, server_side=True)
    elif config.certfile or config.keyfile:
        server.server_close()
        raise ValueError("both certfile and keyfile are needed for HTTPS")
    # Expose the app for tests that start the server on port 0.
    server.musify_app = application  # type: ignore[attr-defined]
    return server
