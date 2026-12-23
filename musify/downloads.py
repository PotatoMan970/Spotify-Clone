"""Offline downloads for the desktop app.

Each account keeps its own downloaded songs under
``data/accounts/<account id>/downloads/``: one audio file per song plus a small
``downloads.json`` index with the track details. The server serves these local
files for ``/api/stream/<videoId>?account=<id>`` so downloaded songs play with
no internet connection.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audio import VIDEO_ID_RE, AudioError, AudioChain
from .models import track_from_local

ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
COPY_CHUNK = 64 * 1024
DOWNLOAD_CHUNK = 1024 * 1024
CONTENT_RANGE_RE = re.compile(r"bytes (\d+)-(\d+)/(\d+|\*)")

MIME_EXTENSIONS = {
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
}


class DownloadError(AudioError):
    """A song could not be saved for offline listening."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_mime(value: Any) -> str:
    mime = str(value or "").split(";")[0].strip().lower()
    return mime if mime.startswith("audio/") else "audio/mp4"


class DownloadManager:
    def __init__(self, accounts_root: Path):
        self.root = Path(accounts_root)
        self._lock = threading.RLock()

    # ── Paths and index ──────────────────────────────────────────────────────
    def downloads_dir(self, account_id: str) -> Path:
        if not ACCOUNT_ID_RE.fullmatch(str(account_id or "")):
            raise ValueError("invalid account id")
        return self.root / account_id / "downloads"

    def index_path(self, account_id: str) -> Path:
        return self.downloads_dir(account_id) / "downloads.json"

    def _read_index(self, account_id: str) -> dict[str, dict[str, Any]]:
        path = self.index_path(account_id)
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, dict):
            return {}
        return {str(key): value for key, value in items.items() if isinstance(value, dict)}

    def _write_index(self, account_id: str, items: dict[str, dict[str, Any]]) -> None:
        path = self.index_path(account_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        payload = {"version": 1, "items": items}
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)

    @staticmethod
    def _fileName(item: dict[str, Any]) -> str:
        name = str(item.get("fileName") or "")
        # Only a plain file name is stored, never a path.
        return name if name and Path(name).name == name and not name.startswith(".") else ""

    def _view(self, item: dict[str, Any]) -> dict[str, Any]:
        track = copy.deepcopy(item.get("track")) if isinstance(item.get("track"), dict) else {}
        track["downloaded"] = True
        track["downloadedAt"] = str(item.get("downloadedAt") or "")
        track["size"] = int(item.get("size") or 0)
        return track

    # ── Queries ──────────────────────────────────────────────────────────────
    def list(self, account_id: str) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_index(account_id)
            changed = False
            views: list[dict[str, Any]] = []
            for video_id, item in items.items():
                name = self._fileName(item)
                if not name or not (self.downloads_dir(account_id) / name).is_file():
                    changed = True
                    continue
                views.append(self._view(item))
            if changed:
                kept = {str(view["id"]): items[str(view["id"])] for view in views if view.get("id")}
                self._write_index(account_id, kept)
            views.sort(key=lambda track: str(track.get("downloadedAt") or ""), reverse=True)
            return views

    def local_file(self, account_id: str, video_id: str) -> dict[str, Any] | None:
        """Return path, MIME type and size when this account has the song on disk."""
        if not VIDEO_ID_RE.fullmatch(str(video_id or "")):
            return None
        try:
            directory = self.downloads_dir(account_id)
        except ValueError:
            return None
        with self._lock:
            item = self._read_index(account_id).get(video_id)
            if not isinstance(item, dict):
                return None
            name = self._fileName(item)
            if not name:
                return None
            path = directory / name
            if not path.is_file():
                return None
            return {
                "path": path,
                "mimeType": normalize_mime(item.get("mimeType")),
                "size": path.stat().st_size,
            }

    def get(self, account_id: str, video_id: str) -> dict[str, Any] | None:
        local = self.local_file(account_id, video_id)
        if local is None:
            return None
        with self._lock:
            item = self._read_index(account_id).get(video_id)
            return self._view(item) if isinstance(item, dict) else None

    # ── Download and remove ──────────────────────────────────────────────────
    def download(self, account_id: str, raw_track: Any, audio_chain: AudioChain) -> dict[str, Any]:
        """Fetch the song's audio and save it for offline playback."""
        directory = self.downloads_dir(account_id)
        track = track_from_local(raw_track)
        video_id = track["id"]
        if not VIDEO_ID_RE.fullmatch(video_id):
            raise ValueError("invalid video id")

        existing = self.get(account_id, video_id)
        if existing is not None:
            return existing

        stream = audio_chain.resolve(video_id)
        if stream.content_length and stream.content_length > MAX_DOWNLOAD_BYTES:
            raise DownloadError("this song is larger than the 300 MB download limit")
        temp: Path | None = None
        try:
            directory.mkdir(parents=True, exist_ok=True)
            temp = directory / f".{video_id}.{uuid.uuid4().hex[:8]}.part"
            mime = normalize_mime(stream.mime_type)
            offset = 0
            total: int | None = stream.content_length or None
            range_header = f"bytes=0-{DOWNLOAD_CHUNK - 1}"
            # Fetch in ranged chunks. The YouTube CDN throttles a plain full
            # download, but answers Range requests at full speed.
            with temp.open("wb") as handle:
                while True:
                    upstream = audio_chain.open_upstream(stream, range_header)
                    try:
                        status = upstream.status
                        mime = normalize_mime(upstream.headers.get("content-type") or mime)
                        if status == 200:
                            if offset > 0:
                                raise DownloadError("the audio server stopped honoring range requests")
                            while True:
                                chunk = upstream.read(COPY_CHUNK)
                                if not chunk:
                                    break
                                offset += len(chunk)
                                if offset > MAX_DOWNLOAD_BYTES:
                                    raise DownloadError("this song is larger than the 300 MB download limit")
                                handle.write(chunk)
                            total = offset
                            break
                        if status != 206:
                            raise DownloadError(f"the audio server returned HTTP {status}")
                        match = CONTENT_RANGE_RE.fullmatch(str(upstream.headers.get("content-range") or "").strip())
                        if match:
                            start = int(match.group(1))
                            finish = int(match.group(2))
                            if match.group(3) != "*":
                                total = int(match.group(3))
                            if start != offset or finish < start:
                                raise DownloadError("the audio server returned an unexpected byte range")
                        if total is not None and total > MAX_DOWNLOAD_BYTES:
                            raise DownloadError("this song is larger than the 300 MB download limit")
                        before = offset
                        while True:
                            chunk = upstream.read(COPY_CHUNK)
                            if not chunk:
                                break
                            offset += len(chunk)
                            if offset > MAX_DOWNLOAD_BYTES:
                                raise DownloadError("this song is larger than the 300 MB download limit")
                            handle.write(chunk)
                        if offset == before:
                            raise DownloadError("YouTube returned an empty audio file")
                        if total is None:
                            # No length was advertised: fetch the rest in one open range.
                            if range_header.endswith("-"):
                                break
                            range_header = f"bytes={offset}-"
                            continue
                        if offset >= total:
                            break
                        range_header = f"bytes={offset}-{min(offset + DOWNLOAD_CHUNK - 1, total - 1)}"
                    finally:
                        try:
                            upstream.close()
                        except Exception:
                            pass
                handle.flush()
                os.fsync(handle.fileno())
            size = offset
            if size == 0:
                raise DownloadError("YouTube returned an empty audio file")
            ext = MIME_EXTENSIONS.get(mime, ".m4a")
            final = directory / f"{video_id}{ext}"
            os.replace(temp, final)
            temp = None
            item = {
                "track": track,
                "fileName": final.name,
                "mimeType": mime,
                "size": size,
                "downloadedAt": _now(),
            }
            with self._lock:
                items = self._read_index(account_id)
                previous = items.get(video_id)
                items[video_id] = item
                self._write_index(account_id, items)
                if isinstance(previous, dict):
                    old_name = self._fileName(previous)
                    if old_name and old_name != final.name:
                        try:
                            (directory / old_name).unlink()
                        except OSError:
                            pass
                return self._view(item)
        except AudioError:
            raise
        except OSError as exc:
            raise DownloadError(f"could not save the song: {exc}") from exc
        finally:
            if temp is not None:
                try:
                    temp.unlink()
                except OSError:
                    pass

    def delete(self, account_id: str, video_id: str) -> bool:
        if not VIDEO_ID_RE.fullmatch(str(video_id or "")):
            raise ValueError("invalid video id")
        directory = self.downloads_dir(account_id)
        with self._lock:
            items = self._read_index(account_id)
            item = items.pop(video_id, None)
            if item is None:
                return False
            self._write_index(account_id, items)
        name = self._fileName(item) if isinstance(item, dict) else ""
        if name:
            try:
                (directory / name).unlink()
            except OSError:
                pass
        return True
