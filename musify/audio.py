"""Audio resolution and proxying, in the spirit of Rustify's backend chain.

Default order:
1. YouTube's own InnerTube player, using the visionOS client profile. It
   returns directly playable URLs in about half a second, with no JavaScript
   deciphering. A visitor id is cached and a 1.2 MB probe catches streams that
   the CDN cuts off after the first megabyte.
2. yt-dlp, slower but self-updating, as the fallback.

The browser only sees `/api/stream/<videoId>`. The server asks the chain for a
fresh URL and relays range requests, so seeking works and expired URLs are
replaced without restarting playback.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

API = "https://youtubei.googleapis.com/youtubei/v1"
PROBE_AT = 1_200_000
MAX_VISITOR_TRIES = 3
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
DEFAULT_STREAM_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


class AudioError(RuntimeError):
    """No usable audio stream was found."""


@dataclass(frozen=True)
class ClientProfile:
    key: str
    client_name: str
    client_id: int
    client_version: str
    user_agent: str
    device_make: str = ""
    device_model: str = ""
    os_name: str = ""
    os_version: str = ""


def _vision_os(version: str, model: str) -> ClientProfile:
    return ClientProfile(
        key=f"visionos-{version}",
        client_name="VISIONOS",
        client_id=101,
        client_version=version,
        user_agent=f"com.google.visionosyoutube/{version} ({model}; U; CPU visionOS 26_6_1 like Mac OS X; en_US) gzip",
        device_make="Apple",
        device_model=model,
        os_name="visionOS",
        os_version="26.6.1",
    )


DEFAULT_CLIENTS: tuple[ClientProfile, ...] = (
    _vision_os("1.03", "RealityDevice17,1"),
    _vision_os("1.02", "RealityDevice14,1"),
)


@dataclass(frozen=True)
class ResolvedStream:
    video_id: str
    url: str
    mime_type: str
    client: str
    itag: int = 0
    bitrate: int = 0
    content_length: int | None = None
    expires_at: int | None = None  # milliseconds since epoch
    headers: dict[str, str] = field(default_factory=dict)


def context_client(profile: ClientProfile, visitor: str | None = None) -> dict[str, Any]:
    client: dict[str, Any] = {
        "clientName": profile.client_name,
        "clientVersion": profile.client_version,
        "hl": "en",
        "gl": "US",
    }
    for name, value in (
        ("deviceMake", profile.device_make),
        ("deviceModel", profile.device_model),
        ("osName", profile.os_name),
        ("osVersion", profile.os_version),
    ):
        if value:
            client[name] = value
    if visitor:
        client["visitorData"] = visitor
    return client


def _number(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def expire_param(url: str) -> int | None:
    try:
        query = urllib.parse.urlparse(url).query
        raw = urllib.parse.parse_qs(query).get("expire", [None])[0]
        return int(raw) * 1000 if raw else None
    except (TypeError, ValueError):
        return None


def pick_audio(
    player: dict[str, Any],
    *,
    prefer: str = "aac",
    max_kbps: int = 0,
    client: str = "",
) -> ResolvedStream:
    """Pick the best directly playable audio format from a `/player` answer."""
    status_obj = player.get("playabilityStatus") or {}
    status = str(status_obj.get("status") or "")
    if status != "OK":
        reason = str(status_obj.get("reason") or "").strip()
        raise AudioError(f"{status} {reason}".strip() or "video is not playable")

    formats = ((player.get("streamingData") or {}).get("adaptiveFormats") or [])
    candidates: list[dict[str, Any]] = []
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        mime = str(fmt.get("mimeType") or "")
        if not mime.startswith("audio/") or not fmt.get("url"):
            continue
        if fmt.get("isDrc"):
            continue
        audio_track = fmt.get("audioTrack")
        if isinstance(audio_track, dict) and audio_track.get("audioIsDefault") is False:
            continue
        bitrate = _number(fmt.get("bitrate")) or 0
        if max_kbps and bitrate > max_kbps * 1000:
            continue
        candidates.append(fmt)
    if not candidates:
        raise AudioError("no directly playable audio format")

    wanted = {"opus": "audio/webm", "aac": "audio/mp4"}.get(prefer)

    def sort_key(fmt: dict[str, Any]) -> tuple[int, int]:
        mime = str(fmt.get("mimeType") or "")
        preferred = 1 if wanted and mime.startswith(wanted) else 0
        return preferred, _number(fmt.get("bitrate")) or 0

    chosen = max(candidates, key=sort_key)
    url = str(chosen["url"])
    loudness = chosen.get("loudnessDb")
    if loudness is None:
        loudness = ((player.get("playerConfig") or {}).get("audioConfig") or {}).get("loudnessDb")
    return ResolvedStream(
        video_id=str(player.get("videoDetails", {}).get("videoId") or ""),
        url=url,
        mime_type=str(chosen.get("mimeType") or "audio/mp4").split(";")[0],
        client=client,
        itag=_number(chosen.get("itag")) or 0,
        bitrate=_number(chosen.get("bitrate")) or 0,
        content_length=_number(chosen.get("contentLength")),
        expires_at=expire_param(url),
        headers={"User-Agent": ""},  # filled by the resolver with its client profile
    )


class TransportResponse:
    """A small wrapper around an urllib response (or a test double)."""

    def __init__(
        self,
        status: int,
        headers: dict[str, str] | None = None,
        raw: Any = None,
        body: bytes = b"",
    ):
        self.status = status
        self.headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        self._raw = raw
        self._body = body
        self._offset = 0

    def read(self, size: int = -1) -> bytes:
        if self._raw is not None:
            return self._raw.read(size)
        if size is None or size < 0:
            chunk = self._body[self._offset :]
            self._offset = len(self._body)
            return chunk
        chunk = self._body[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk

    def close(self) -> None:
        if self._raw is not None:
            try:
                self._raw.close()
            except Exception:
                pass


class UrllibTransport:
    """Real HTTP. Tests swap this for a fake with the same two methods."""

    def post_json(
        self, url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float = 15
    ) -> tuple[int, bytes]:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return getattr(response, "status", 200), response.read()
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            finally:
                exc.close()
            return exc.code, body

    def open(self, url: str, headers: dict[str, str], timeout: float = 20) -> TransportResponse:
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            response = urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            return TransportResponse(exc.code, dict(exc.headers.items()), raw=exc)
        return TransportResponse(
            getattr(response, "status", 200), dict(response.headers.items()), raw=response
        )


class _LoginRequired(Exception):
    pass


class InnertubeResolver:
    """Direct YouTube audio from the InnerTube `/player` endpoint."""

    name = "innertube"

    def __init__(
        self,
        transport: Any = None,
        clients: tuple[ClientProfile, ...] = DEFAULT_CLIENTS,
        *,
        prefer: str = "aac",
        max_kbps: int = 0,
    ):
        self.transport = transport or UrllibTransport()
        self.clients = tuple(clients) or DEFAULT_CLIENTS
        self.prefer = prefer
        self.max_kbps = max_kbps
        self._lock = threading.RLock()
        self._visitor_value: str | None = None
        self._visitor_fetched = 0.0
        self._last_good: str | None = None

    # ── Visitor ──────────────────────────────────────────────────────────────
    def forget_visitor(self) -> None:
        with self._lock:
            self._visitor_value = None
            self._visitor_fetched = 0.0

    def _visitor(self, profile: ClientProfile) -> str | None:
        with self._lock:
            if self._visitor_value and time.monotonic() - self._visitor_fetched < 24 * 3600:
                return self._visitor_value
        payload = {"context": {"client": context_client(profile)}}
        try:
            status, raw = self.transport.post_json(
                f"{API}/visitor_id?prettyPrint=false", self._headers(profile, None), payload, timeout=10
            )
        except Exception:
            return None
        if not (200 <= status < 300):
            return None
        try:
            visitor = json.loads(raw)["responseContext"]["visitorData"]
        except (ValueError, KeyError, TypeError):
            return None
        with self._lock:
            self._visitor_value = str(visitor)
            self._visitor_fetched = time.monotonic()
        return self._visitor_value

    @staticmethod
    def _headers(profile: ClientProfile, visitor: str | None) -> dict[str, str]:
        headers = {
            "User-Agent": profile.user_agent,
            "X-YouTube-Client-Name": str(profile.client_id),
            "X-YouTube-Client-Version": profile.client_version,
        }
        if visitor:
            headers["X-Goog-Visitor-Id"] = visitor
        return headers

    # ── Probe and resolution ─────────────────────────────────────────────────
    def _serves_whole(self, stream: ResolvedStream) -> bool:
        if not stream.content_length or stream.content_length <= PROBE_AT:
            return True
        try:
            response = self.transport.open(
                stream.url,
                {**stream.headers, "Range": f"bytes={PROBE_AT}-{PROBE_AT}"},
                timeout=8,
            )
            status = response.status
            response.close()
        except Exception:
            # A transport error is not proof of a cut stream. Let playback decide.
            return True
        return status != 403

    def _ask(self, video_id: str) -> ResolvedStream:
        with self._lock:
            ordered = list(self.clients)
            if self._last_good:
                index = next((i for i, c in enumerate(ordered) if c.key == self._last_good), None)
                if index is not None:
                    ordered.insert(0, ordered.pop(index))
        visitor = self._visitor(ordered[0])
        reasons: list[str] = []
        for profile in ordered:
            payload = {
                "context": {"client": context_client(profile, visitor)},
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True,
            }
            try:
                status, raw = self.transport.post_json(
                    f"{API}/player?prettyPrint=false",
                    self._headers(profile, visitor),
                    payload,
                    timeout=8,
                )
            except Exception as exc:
                raise AudioError(f"YouTube audio service is not reachable ({_short(exc)})") from exc
            if not (200 <= status < 300):
                reasons.append(f"{profile.key}: HTTP {status}")
                if status == 429:
                    raise AudioError("YouTube is rate limiting audio requests")
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                reasons.append(f"{profile.key}: invalid JSON")
                continue
            try:
                picked = pick_audio(
                    data, prefer=self.prefer, max_kbps=self.max_kbps, client=profile.key
                )
            except AudioError as exc:
                reasons.append(f"{profile.key}: {exc}")
                continue
            with self._lock:
                self._last_good = profile.key
            return ResolvedStream(
                video_id=video_id,
                url=picked.url,
                mime_type=picked.mime_type,
                client=profile.key,
                itag=picked.itag,
                bitrate=picked.bitrate,
                content_length=picked.content_length,
                expires_at=picked.expires_at,
                headers={"User-Agent": profile.user_agent},
            )
        joined = "; ".join(reasons) or "no client returned a stream"
        if reasons and all("LOGIN_REQUIRED" in reason for reason in reasons):
            raise _LoginRequired()
        raise AudioError(joined)

    def resolve(self, video_id: str) -> ResolvedStream:
        with self._lock:
            visitor_tries = 0
            last_error = "no playable stream"
            for _ in range(MAX_VISITOR_TRIES):
                try:
                    stream = self._ask(video_id)
                except _LoginRequired:
                    last_error = "YouTube asked for a sign-in"
                    if visitor_tries >= 1:
                        break
                    visitor_tries += 1
                    self.forget_visitor()
                    continue
                if self._serves_whole(stream):
                    return stream
                last_error = "the audio server refuses the stream past 1 MB"
                self.forget_visitor()
            raise AudioError(last_error)


class YtDlpResolver:
    """Fallback resolver using yt-dlp's Python API."""

    name = "yt-dlp"

    def resolve(self, video_id: str) -> ResolvedStream:
        try:
            import yt_dlp  # type: ignore
        except ImportError as exc:
            raise AudioError("yt-dlp is not installed") from exc
        options = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "socket_timeout": 15,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        except Exception as exc:
            raise AudioError(_short(exc)) from exc
        if not isinstance(info, dict):
            raise AudioError("yt-dlp returned no information")
        if info.get("entries"):
            info = next((entry for entry in info["entries"] if entry), None) or {}
        url = info.get("url")
        headers = info.get("http_headers") if isinstance(info.get("http_headers"), dict) else {}
        if not url:
            requested = info.get("requested_formats") or info.get("requested_downloads") or []
            if requested and isinstance(requested[0], dict) and requested[0].get("url"):
                url = requested[0]["url"]
                headers = requested[0].get("http_headers") or headers
        if not url:
            raise AudioError("yt-dlp returned no audio URL")
        ext = str(info.get("ext") or "m4a").lower()
        mime = {
            "m4a": "audio/mp4",
            "mp4": "audio/mp4",
            "webm": "audio/webm",
            "opus": "audio/ogg",
            "mp3": "audio/mpeg",
        }.get(ext, "audio/mp4")
        size = _number(info.get("filesize") or info.get("filesize_approx"))
        bitrate = _number(info.get("abr") or 0) or 0
        return ResolvedStream(
            video_id=video_id,
            url=str(url),
            mime_type=mime,
            client="yt-dlp",
            bitrate=bitrate * 1000,
            content_length=size,
            expires_at=None,
            headers={**headers, "User-Agent": str(headers.get("User-Agent") or DEFAULT_STREAM_UA)},
        )


class AudioChain:
    """Try each resolver in order and cache the winning stream."""

    def __init__(
        self,
        resolvers: list[Any] | None = None,
        *,
        transport: Any = None,
        cache_seconds: int = 600,
    ):
        self.resolvers = resolvers if resolvers is not None else [InnertubeResolver(), YtDlpResolver()]
        self.transport = transport or UrllibTransport()
        self.cache_seconds = cache_seconds
        self._cache: dict[str, tuple[float, ResolvedStream]] = {}
        self._lock = threading.RLock()

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def resolve(self, video_id: str, *, force: bool = False) -> ResolvedStream:
        if not VIDEO_ID_RE.fullmatch(video_id):
            raise AudioError("invalid video id")
        now = time.monotonic()
        with self._lock:
            if not force:
                hit = self._cache.get(video_id)
                if hit and hit[0] > now:
                    return hit[1]
            errors: list[str] = []
            for resolver in self.resolvers:
                try:
                    stream = resolver.resolve(video_id)
                except AudioError as exc:
                    errors.append(f"{getattr(resolver, 'name', 'resolver')}: {exc}")
                    continue
                except Exception as exc:  # A broken add-on must not block the next one.
                    errors.append(f"{getattr(resolver, 'name', 'resolver')}: {_short(exc)}")
                    continue
                ttl = float(self.cache_seconds)
                if stream.expires_at:
                    until_expiry = stream.expires_at / 1000 - time.time() - 120
                    ttl = min(ttl, max(30.0, until_expiry))
                self._cache[video_id] = (time.monotonic() + ttl, stream)
                return stream
            raise AudioError("No audio source could play this song. " + " | ".join(errors))

    def invalidate(self, video_id: str) -> None:
        with self._lock:
            self._cache.pop(video_id, None)

    def open_upstream(self, stream: ResolvedStream, range_header: str | None = None) -> TransportResponse:
        """Open the CDN URL, re-resolving once if the URL expired."""

        def request(current: ResolvedStream) -> TransportResponse:
            headers = dict(current.headers or {})
            headers.setdefault("User-Agent", DEFAULT_STREAM_UA)
            if range_header:
                headers["Range"] = range_header
            return self.transport.open(current.url, headers, timeout=20)

        response = request(stream)
        if response.status in (403, 404, 410):
            response.close()
            self.invalidate(stream.video_id)
            try:
                stream = self.resolve(stream.video_id, force=True)
            except AudioError as exc:
                raise AudioError(f"the audio URL expired and could not be renewed ({exc})") from exc
            response = request(stream)
        if response.status >= 400:
            status = response.status
            response.close()
            raise AudioError(f"the audio server returned HTTP {status}")
        return response


def _short(exc: Exception | str) -> str:
    text = " ".join(str(exc).split())
    return (text or "unknown error")[:220]
