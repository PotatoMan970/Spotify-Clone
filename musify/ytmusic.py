"""YouTube Music catalogue adapter.

`ytmusicapi` talks to YouTube Music's own web client, without an account. This
module keeps all YouTube-specific shapes in one place, normalises them for the
UI and caches answers for a few minutes. A failed shelf, suggestion list or
lyrics lookup degrades to an empty result instead of taking down the page.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .models import (
    artist_line,
    normalize_album,
    normalize_artist,
    normalize_artists,
    normalize_playlist,
    normalize_track,
    parse_duration,
    pick_thumbnail,
    youtube_thumbnail,
)

SEARCH_FILTERS = {
    "songs": "songs",
    "albums": "albums",
    "artists": "artists",
    "playlists": "playlists",
    "videos": "videos",
}

_MISSING = object()


class UpstreamError(RuntimeError):
    """YouTube Music did not return usable data."""


class YTMusicService:
    def __init__(self, client: Any = None, *, country: str = "US", language: str = "en"):
        self._client = client
        self._country = country
        self._language = language
        self._lock = threading.RLock()
        self._cache: dict[tuple[Any, ...], tuple[float, Any]] = {}

    # ── Infrastructure ───────────────────────────────────────────────────────
    def _yt(self) -> Any:
        if self._client is None:
            try:
                from ytmusicapi import YTMusic
            except ImportError as exc:  # pragma: no cover - depends on environment
                raise UpstreamError("ytmusicapi is not installed. Run: pip install -r requirements.txt") from exc
            self._client = YTMusic(language=self._language, location=self._country)
        return self._client

    def _cached(
        self,
        key: tuple[Any, ...],
        ttl: float,
        loader: Callable[[], Any],
        *,
        default: Any = _MISSING,
    ) -> Any:
        """Return a cached value, calling YouTube inside the lock on a miss.

        The ytmusicapi session is not shared concurrently, so one lock covers
        both the cache and the network call. Requests are short and this also
        stops two tabs from asking for the same search twice.
        """
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] > now:
                return hit[1]
            try:
                value = loader()
            except Exception as exc:
                if default is _MISSING:
                    raise UpstreamError(_short_error(exc)) from exc
                value = default
            self._cache[key] = (now + ttl, value)
            return value

    # ── Normalisation ────────────────────────────────────────────────────────
    @staticmethod
    def _home_item(raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        if raw.get("podcastId") or raw.get("episodeId"):
            return None
        if raw.get("videoId"):
            return normalize_track(raw)
        if raw.get("browseId"):
            browse = str(raw["browseId"])
            if browse.startswith("MPSP") or raw.get("podcastId"):
                return None
            if raw.get("subscribers") is not None or raw.get("artist"):
                return normalize_artist(raw)
            return normalize_album(raw)
        if raw.get("playlistId"):
            return normalize_playlist(raw)
        return None

    @classmethod
    def _search_item(cls, raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        kind = raw.get("resultType")
        if kind in ("song", "video"):
            return normalize_track(raw)
        if kind == "album":
            return normalize_album(raw)
        if kind == "artist":
            return normalize_artist(raw)
        if kind == "playlist":
            return normalize_playlist(raw)
        return None

    @staticmethod
    def _moods(raw: Any) -> list[dict[str, str]]:
        if isinstance(raw, dict):
            groups = list(raw.items())
        elif isinstance(raw, list):
            groups = [("Browse", raw)]
        else:
            return []
        moods: list[dict[str, str]] = []
        for category, entries in groups:
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                title = str(entry.get("title") or "").strip()
                params = str(entry.get("params") or "").strip()
                if title and params:
                    moods.append({"title": title, "params": params, "category": str(category)})
        return moods

    # ── Home ─────────────────────────────────────────────────────────────────
    def home(self) -> dict[str, Any]:
        moods = self._cached(("moods",), 1800, lambda: self._moods(self._yt().get_mood_categories()), default=[])
        shelves = self._cached(("home", self._country), 300, self._load_home, default=None)
        if shelves is None:
            raise UpstreamError("YouTube Music home is not reachable right now")
        return {"moods": moods, "shelves": shelves}

    def _load_home(self) -> list[dict[str, Any]]:
        raw_sections = self._yt().get_home(limit=20) or []
        shelves: list[dict[str, Any]] = []
        seen_sections: set[str] = set()
        for section in raw_sections:
            if not isinstance(section, dict):
                continue
            title = str(section.get("title") or "Made for you").strip()
            if title in seen_sections:  # YouTube occasionally repeats a shelf
                continue
            items: list[dict[str, Any]] = []
            seen_ids: set[tuple[str, str]] = set()
            for raw in section.get("contents") or []:
                item = self._home_item(raw)
                if not item:
                    continue
                key = (item["type"], item["id"])
                if key in seen_ids:
                    continue
                seen_ids.add(key)
                items.append(item)
                if len(items) >= 20:
                    break
            if items:
                seen_sections.add(title)
                shelves.append({"title": title, "items": items})
        return shelves

    # ── Search ───────────────────────────────────────────────────────────────
    def search(self, query: str, filter_name: str = "all") -> dict[str, Any]:
        clean = " ".join(str(query or "").split())
        if not clean:
            return self._empty_search(filter_name)
        filter_name = filter_name if filter_name in SEARCH_FILTERS or filter_name == "all" else "all"

        def load() -> dict[str, Any]:
            client = self._yt()
            groups: dict[str, list[dict[str, Any]]] = {
                "songs": [], "albums": [], "artists": [], "playlists": [], "videos": []
            }
            top: dict[str, Any] | None = None
            if filter_name == "all":
                raw = client.search(clean, limit=40) or []
                for entry in raw:
                    item = self._search_item(entry)
                    if not item:
                        continue
                    if entry.get("category") == "Top result" and top is None:
                        top = item
                        continue
                    # Videos are tracks for playback, but they belong in the Videos shelf.
                    bucket = "videos" if entry.get("resultType") == "video" else _bucket(item["type"])
                    if bucket:
                        groups[bucket].append(item)
                # ytmusicapi's unfiltered search omits artists and album for some
                # songs. The songs-filtered search returns them, so ask for it only
                # when the mixed answer is missing that information.
                needs_songs = any(not item.get("artists") for item in groups["songs"])
                needs_top = bool(top and top.get("type") == "track" and not top.get("artists"))
                if needs_songs or needs_top:
                    extra = self._filtered_songs(client, clean)
                    if extra:
                        by_id = {item["id"]: item for item in extra}
                        if needs_top and top and top["id"] in by_id:
                            top = by_id[top["id"]]
                        groups["songs"] = extra
                        groups["videos"] = [
                            by_id.get(item["id"], item) if not item.get("artists") else item
                            for item in groups["videos"]
                        ]
                if top and top.get("type") == "track" and not top.get("artists"):
                    # The song may only exist in the unfiltered list; fill it from there.
                    match = next((item for item in groups["songs"] if item["id"] == top["id"]), None)
                    if match and match.get("artists"):
                        top = match
                if top is None:
                    for bucket in ("songs", "artists", "albums", "playlists", "videos"):
                        if groups[bucket]:
                            top = groups[bucket][0]
                            break
            else:
                raw = client.search(clean, filter=SEARCH_FILTERS[filter_name], limit=30) or []
                items = [item for item in (self._search_item(entry) for entry in raw) if item]
                groups[filter_name] = items
                if filter_name == "songs" and items:
                    # The first song is used as a small header, so keep the full list below it.
                    top = None
            return {
                "query": clean,
                "filter": filter_name,
                "top": top,
                "songs": groups["songs"],
                "albums": groups["albums"],
                "artists": groups["artists"],
                "playlists": groups["playlists"],
                "videos": groups["videos"],
            }

        return self._cached(("search", clean.casefold(), filter_name), 300, load)

    def _filtered_songs(self, client: Any, query: str) -> list[dict[str, Any]]:
        """Songs-only search, with duplicate video ids removed. Best-effort."""
        try:
            raw = client.search(query, filter=SEARCH_FILTERS["songs"], limit=15) or []
        except Exception:
            return []
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in raw:
            item = self._search_item(entry)
            if not item or item.get("type") != "track" or item.get("id") in seen:
                continue
            seen.add(item["id"])
            items.append(item)
            if len(items) >= 15:
                break
        return items

    @staticmethod
    def _empty_search(filter_name: str) -> dict[str, Any]:
        return {
            "query": "", "filter": filter_name, "top": None,
            "songs": [], "albums": [], "artists": [], "playlists": [], "videos": [],
        }

    def suggestions(self, query: str) -> list[str]:
        clean = str(query or "").strip()
        if not clean:
            return []
        return self._cached(
            ("suggestions", clean.casefold()),
            300,
            lambda: [str(s) for s in (self._yt().get_search_suggestions(clean) or [])][:8],
            default=[],
        )

    # ── Mood / genre browse ──────────────────────────────────────────────────
    def browse(self, params: str, title: str = "") -> dict[str, Any]:
        def load() -> list[dict[str, Any]]:
            raw = self._yt().get_mood_playlists(params) or []
            playlists = []
            for entry in raw:
                item = normalize_playlist(entry)
                if item:
                    playlists.append(item)
            return playlists

        playlists = self._cached(("browse", params), 900, load, default=None)
        if playlists is None:
            raise UpstreamError("YouTube Music could not load this category")
        return {"title": title.strip() or "Browse", "params": params, "playlists": playlists}

    # ── Album, artist, playlist ──────────────────────────────────────────────
    def album(self, browse_id: str) -> dict[str, Any]:
        raw = self._cached(("album", browse_id), 900, lambda: _require(self._yt().get_album(browse_id)))
        title = str(raw.get("title") or "Album")
        cover = pick_thumbnail(raw.get("thumbnails"))
        artists = normalize_artists(raw.get("artists"))
        album_ref = {"id": browse_id, "name": title}
        tracks: list[dict[str, Any]] = []
        for entry in raw.get("tracks") or []:
            track = normalize_track(entry, fallback_album=album_ref, fallback_thumbnail=cover)
            if track:
                # Album rows belong to this album even when the row omits its id.
                track["album"] = album_ref
                if not track["thumbnail"]:
                    track["thumbnail"] = track["thumbnailUrl"] = cover
                tracks.append(track)
        return {
            "type": "album",
            "id": browse_id,
            "title": title,
            "artists": artists,
            "artist": artist_line(artists),
            "thumbnail": cover,
            "thumbnailUrl": cover,
            "year": str(raw.get("year") or ""),
            "description": str(raw.get("description") or ""),
            "trackCount": len(tracks) or int(raw.get("trackCount") or 0),
            "duration": sum(t["duration"] for t in tracks),
            "tracks": tracks,
        }

    def artist(self, channel_id: str) -> dict[str, Any]:
        raw = self._cached(("artist", channel_id), 900, lambda: _require(self._yt().get_artist(channel_id)))
        banner = pick_thumbnail(raw.get("thumbnails"))
        # Top songs.
        songs_section = raw.get("songs") or {}
        top_tracks: list[dict[str, Any]] = []
        for entry in songs_section.get("results") or []:
            track = normalize_track(entry)
            if track:
                top_tracks.append(track)
        # Discography: albums and singles share one grid; duplicates are dropped.
        albums: list[dict[str, Any]] = []
        seen_albums: set[str] = set()
        for section in ("albums", "singles"):
            for entry in (raw.get(section) or {}).get("results") or []:
                album = normalize_album(entry, fallback_thumbnail=banner)
                if album and album["id"] not in seen_albums:
                    seen_albums.add(album["id"])
                    albums.append(album)
        videos: list[dict[str, Any]] = []
        for entry in (raw.get("videos") or {}).get("results") or []:
            track = normalize_track(entry)
            if track:
                videos.append(track)
        return {
            "type": "artist",
            "id": channel_id,
            "title": str(raw.get("name") or "Artist"),
            "name": str(raw.get("name") or "Artist"),
            "thumbnail": banner,
            "thumbnailUrl": banner,
            "description": str(raw.get("description") or ""),
            "subscribers": str(raw.get("subscribers") or ""),
            "monthlyListeners": str(raw.get("monthlyListeners") or ""),
            "top_tracks": top_tracks,
            "albums": albums,
            "videos": videos,
        }

    def playlist(self, playlist_id: str) -> dict[str, Any]:
        raw = self._cached(("playlist", playlist_id), 600, lambda: _require(self._yt().get_playlist(playlist_id, limit=200)))
        title = str(raw.get("title") or "Playlist")
        cover = pick_thumbnail(raw.get("thumbnails"))
        tracks: list[dict[str, Any]] = []
        for entry in raw.get("tracks") or []:
            track = normalize_track(entry, fallback_thumbnail=cover)
            if track:
                tracks.append(track)
        author_raw = raw.get("author")
        author = str(author_raw.get("name") if isinstance(author_raw, dict) else author_raw or "")
        return {
            "type": "playlist",
            "id": playlist_id,
            "title": title,
            "author": author,
            "description": str(raw.get("description") or ""),
            "thumbnail": cover,
            "thumbnailUrl": cover,
            "year": str(raw.get("year") or ""),
            "trackCount": len(tracks),
            "duration": sum(t["duration"] for t in tracks),
            "tracks": tracks,
            "local": False,
        }

    # ── Radio and lyrics ─────────────────────────────────────────────────────
    def radio(self, video_id: str) -> dict[str, Any]:
        def load() -> list[dict[str, Any]]:
            raw = self._yt().get_watch_playlist(video_id, limit=25, radio=True) or {}
            tracks: list[dict[str, Any]] = []
            seen: set[str] = set()
            for entry in raw.get("tracks") or []:
                track = normalize_track(entry)
                if track and track["id"] not in seen:
                    seen.add(track["id"])
                    tracks.append(track)
            return tracks

        tracks = self._cached(("radio", video_id), 600, load, default=None)
        if tracks is None:
            raise UpstreamError("YouTube Music could not build a radio for this song")
        return {"seed": video_id, "title": "Song radio", "tracks": tracks}

    def lyrics(self, video_id: str) -> dict[str, Any]:
        return self._cached(("lyrics", video_id), 3600, lambda: self._load_lyrics(video_id), default=_no_lyrics(video_id))

    def track_brief(self, video_id: str) -> dict[str, Any] | None:
        """Small title/artist/duration record used by the lyrics fallback."""
        def load() -> dict[str, Any] | None:
            client = self._yt()
            watch = client.get_watch_playlist(video_id, limit=1) or {}
            tracks = watch.get("tracks") or []
            if not tracks or not isinstance(tracks[0], dict):
                return None
            item = tracks[0]
            artists = normalize_artists(item.get("artists") or item.get("author"))
            return {
                "id": video_id,
                "title": str(item.get("title") or ""),
                "artist": artist_line(artists),
                "artists": artists,
                "duration": parse_duration(item.get("length") or item.get("duration")),
            }

        value = self._cached(("track_brief", video_id), 3600, load, default=None)
        return value if isinstance(value, dict) else None

    def _load_lyrics(self, video_id: str) -> dict[str, Any]:
        client = self._yt()
        watch = client.get_watch_playlist(video_id, limit=1) or {}
        browse_id = watch.get("lyrics")
        if not browse_id:
            return _no_lyrics(video_id)
        data: Any = None
        try:
            data = client.get_lyrics(browse_id, timestamps=True)
        except Exception:
            data = None
        if not data:
            try:
                data = client.get_lyrics(browse_id)
            except Exception:
                return _no_lyrics(video_id)
        if not data:
            return _no_lyrics(video_id)
        raw_lines = data.get("lyrics")
        raw_has = data.get("hasTimestamps")
        has_timestamps = raw_has is True or str(raw_has).strip().lower() in ("true", "1", "yes")
        lines: list[dict[str, Any]] = []
        if isinstance(raw_lines, str):
            lines = [{"text": line, "start": None, "end": None} for line in raw_lines.splitlines()]
        elif isinstance(raw_lines, list):
            for line in raw_lines:
                if isinstance(line, dict):
                    text = str(line.get("text") or "")
                    start = line.get("start_time")
                    end = line.get("end_time")
                elif isinstance(line, str):
                    text, start, end = line, None, None
                else:
                    # ytmusicapi returns a LyricLine dataclass for timed lyrics.
                    text = str(getattr(line, "text", "") or "")
                    start = getattr(line, "start_time", None)
                    end = getattr(line, "end_time", None)
                if has_timestamps and start is not None:
                    try:
                        start_ms = int(float(start))
                    except (TypeError, ValueError):
                        start_ms = None
                    try:
                        end_ms = int(float(end)) if end is not None else None
                    except (TypeError, ValueError):
                        end_ms = None
                    if start_ms is not None:
                        if end_ms is not None and end_ms <= start_ms:
                            end_ms = None
                        lines.append({"text": text, "start": start_ms, "end": end_ms})
                        continue
                lines.append({"text": text, "start": None, "end": None})
        if not lines:
            return _no_lyrics(video_id)
        timed = sorted((line for line in lines if line["start"] is not None), key=lambda line: line["start"])
        for index, line in enumerate(timed):
            if line["end"] is None:
                line["end"] = timed[index + 1]["start"] if index + 1 < len(timed) else None
        source = str(data.get("source") or "YouTube Music").strip()
        if source.lower().startswith("source:"):
            source = source.split(":", 1)[1].strip() or "YouTube Music"
        has_synced = has_timestamps and any(line["start"] is not None for line in lines)
        return {
            "videoId": video_id,
            "lines": lines,
            "plain": "\n".join(str(line.get("text") or "") for line in lines) if not has_synced else "",
            "source": source,
            "provider": "youtube",
            "hasTimestamps": has_synced,
        }


def _bucket(result_type: str) -> str | None:
    return {
        "track": "songs",
        "album": "albums",
        "artist": "artists",
        "playlist": "playlists",
    }.get(result_type)


def _no_lyrics(video_id: str = "") -> dict[str, Any]:
    return {
        "videoId": video_id,
        "lines": [],
        "plain": "",
        "source": None,
        "provider": None,
        "hasTimestamps": False,
    }


def _require(value: Any) -> Any:
    if value is None:
        raise LookupError("not found on YouTube Music")
    return value


def _short_error(exc: Exception) -> str:
    text = " ".join(str(exc).split())
    if not text:
        text = exc.__class__.__name__
    return text[:280]
