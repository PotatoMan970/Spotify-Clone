"""Local library and player state, saved as one versioned JSON file.

The store is deliberately small: likes, local playlists, saved albums and
artists, recent plays and searches, plus the last player snapshot. Writes are
atomic (temp file then replace) so a crash cannot leave half a library behind.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import search
from .models import track_from_local

SCHEMA_VERSION = 1
MAX_RECENT = 50
MAX_SEARCHES = 10
DISLIKED_PLAYLIST_ID = "disliked-songs"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sync_disliked_playlist(state: dict[str, Any]) -> None:
    disliked = state.get("disliked") or []
    stamp = str(disliked[0].get("addedAt") or "") if disliked else ""
    thumb = str(disliked[0].get("thumbnail") or "") if disliked else ""
    playlist = next((p for p in state["playlists"] if p.get("id") == DISLIKED_PLAYLIST_ID), None)
    if playlist is None:
        stamp = stamp or now_iso()
        playlist = {
            "type": "playlist",
            "id": DISLIKED_PLAYLIST_ID,
            "title": "Disliked Songs",
            "name": "Disliked Songs",
            "description": "Songs you disliked. Musify skips them in queues and radio.",
            "author": "You",
            "thumbnail": "",
            "thumbnailUrl": "",
            "trackCount": 0,
            "tracks": [],
            "createdAt": stamp,
            "updatedAt": stamp,
            "local": True,
            "special": "disliked",
        }
        state["playlists"].insert(0, playlist)
    playlist["type"] = "playlist"
    playlist["title"] = "Disliked Songs"
    playlist["name"] = "Disliked Songs"
    playlist["description"] = "Songs you disliked. Musify skips them in queues and radio."
    playlist["author"] = "You"
    playlist["local"] = True
    playlist["special"] = "disliked"
    playlist["tracks"] = copy.deepcopy(disliked)
    playlist["trackCount"] = len(disliked)
    playlist["thumbnail"] = playlist["thumbnailUrl"] = thumb
    if stamp:
        playlist["updatedAt"] = stamp


def default_state() -> dict[str, Any]:
    state = {
        "version": SCHEMA_VERSION,
        "liked": [],
        "disliked": [],
        "playlists": [],
        "savedAlbums": [],
        "savedArtists": [],
        "recent": [],
        "recentSearches": [],
        "player": {
            "tracks": [],
            "index": -1,
            "order": [],
            "shuffle": False,
            "repeat": "off",
            "source": None,
            "position": 0,
            "volume": 0.8,
        },
    }
    _sync_disliked_playlist(state)
    return state


def _upgrade(raw: Any) -> dict[str, Any]:
    state = default_state()
    if not isinstance(raw, dict):
        return state
    for key in ("liked", "disliked", "playlists", "savedAlbums", "savedArtists", "recent", "recentSearches"):
        value = raw.get(key)
        if isinstance(value, list):
            state[key] = value
    if isinstance(raw.get("player"), dict):
        state["player"].update(raw["player"])
    _sync_disliked_playlist(state)
    state["version"] = SCHEMA_VERSION
    return state


class LibraryStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._state = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return default_state()
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                return _upgrade(json.load(handle))
        except (OSError, ValueError):
            # Keep a copy of a damaged file instead of silently destroying it.
            try:
                self.path.replace(self.path.with_suffix(".corrupt.json"))
            except OSError:
                pass
            return default_state()

    def _write_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        payload = json.dumps(self._state, ensure_ascii=False, separators=(",", ":"))
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, self.path)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._state)

    # ── Likes ────────────────────────────────────────────────────────────────
    def toggle_like(self, raw_track: Any) -> tuple[dict[str, Any], bool]:
        track = track_from_local(raw_track)
        with self._lock:
            liked = self._state["liked"]
            existing = next((i for i, t in enumerate(liked) if t.get("id") == track["id"]), None)
            if existing is None:
                track["addedAt"] = now_iso()
                liked.insert(0, track)
                is_liked = True
            else:
                liked.pop(existing)
                is_liked = False
            if is_liked:
                self._state["disliked"][:] = [t for t in self._state["disliked"] if t.get("id") != track["id"]]
            _sync_disliked_playlist(self._state)
            self._write_locked()
            return copy.deepcopy(self._state), is_liked

    def toggle_dislike(self, raw_track: Any) -> tuple[dict[str, Any], bool]:
        track = track_from_local(raw_track)
        with self._lock:
            disliked = self._state["disliked"]
            existing = next((i for i, t in enumerate(disliked) if t.get("id") == track["id"]), None)
            if existing is None:
                track["addedAt"] = now_iso()
                disliked.insert(0, track)
                is_disliked = True
            else:
                disliked.pop(existing)
                is_disliked = False
            if is_disliked:
                self._state["liked"][:] = [t for t in self._state["liked"] if t.get("id") != track["id"]]
            _sync_disliked_playlist(self._state)
            self._write_locked()
            return copy.deepcopy(self._state), is_disliked

    def is_liked(self, video_id: str) -> bool:
        with self._lock:
            return any(t.get("id") == video_id for t in self._state["liked"])

    # ── Local playlists ──────────────────────────────────────────────────────
    def create_playlist(self, name: Any, description: Any = "", raw_track: Any = None) -> dict[str, Any]:
        clean_name = self._clean_name(name)
        clean_description = str(description or "").strip()[:1000]
        stamp = now_iso()
        playlist = {
            "type": "playlist",
            "id": f"local-{uuid.uuid4().hex[:12]}",
            "title": clean_name,
            "name": clean_name,
            "description": clean_description[:300],
            "author": "You",
            "thumbnail": "",
            "thumbnailUrl": "",
            "trackCount": 0,
            "tracks": [],
            "createdAt": stamp,
            "updatedAt": stamp,
            "local": True,
        }
        if raw_track is not None:
            track = track_from_local(raw_track)
            track["addedAt"] = stamp
            playlist["tracks"].append(track)
            playlist["trackCount"] = 1
            playlist["thumbnail"] = playlist["thumbnailUrl"] = track["thumbnail"]
        with self._lock:
            self._state["playlists"].insert(0, playlist)
            self._write_locked()
            return copy.deepcopy(playlist)

    def _find_playlist(self, playlist_id: str) -> dict[str, Any]:
        for playlist in self._state["playlists"]:
            if playlist.get("id") == playlist_id:
                return playlist
        raise KeyError("playlist not found")

    @staticmethod
    def _clean_name(name: Any) -> str:
        clean = str(name or "").strip()
        if not clean:
            raise ValueError("playlist name is required")
        return clean[:120]

    def update_playlist(self, playlist_id: str, name: Any = None, description: Any = None) -> dict[str, Any]:
        if playlist_id == DISLIKED_PLAYLIST_ID:
            raise ValueError("Disliked Songs is managed by the dislike button")
        with self._lock:
            playlist = self._find_playlist(playlist_id)
            if name is not None:
                clean = self._clean_name(name)
                playlist["title"] = playlist["name"] = clean
            if description is not None:
                clean_desc = str(description).strip()[:300]
                playlist["description"] = clean_desc
            playlist["updatedAt"] = now_iso()
            self._write_locked()
            return copy.deepcopy(playlist)

    def delete_playlist(self, playlist_id: str) -> None:
        if playlist_id == DISLIKED_PLAYLIST_ID:
            raise ValueError("Disliked Songs can not be deleted")
        with self._lock:
            playlist = self._find_playlist(playlist_id)
            self._state["playlists"].remove(playlist)
            self._write_locked()

    def _refresh_playlist_meta(self, playlist: dict[str, Any]) -> None:
        tracks = playlist["tracks"]
        playlist["trackCount"] = len(tracks)
        playlist["thumbnail"] = tracks[0]["thumbnail"] if tracks else ""
        playlist["thumbnailUrl"] = playlist["thumbnail"]
        playlist["updatedAt"] = now_iso()

    def add_to_playlist(self, playlist_id: str, raw_track: Any, position: Any = None) -> dict[str, Any]:
        if playlist_id == DISLIKED_PLAYLIST_ID:
            raise ValueError("Use Dislike song to add songs to Disliked Songs")
        track = track_from_local(raw_track)
        with self._lock:
            playlist = self._find_playlist(playlist_id)
            track["addedAt"] = now_iso()
            tracks = playlist["tracks"]
            if position is None:
                tracks.append(track)
            else:
                try:
                    at = max(0, min(len(tracks), int(position)))
                except (TypeError, ValueError):
                    at = len(tracks)
                tracks.insert(at, track)
            self._refresh_playlist_meta(playlist)
            self._write_locked()
            return copy.deepcopy(playlist)

    def remove_from_playlist(self, playlist_id: str, video_id: Any, index: Any = None) -> dict[str, Any]:
        target = str(video_id or "")
        with self._lock:
            if playlist_id == DISLIKED_PLAYLIST_ID:
                disliked = self._state["disliked"]
                removed = False
                if index is not None:
                    try:
                        at = int(index)
                    except (TypeError, ValueError):
                        at = -1
                    if 0 <= at < len(disliked) and (not target or disliked[at].get("id") == target):
                        disliked.pop(at)
                        removed = True
                if not removed:
                    for i, track in enumerate(disliked):
                        if track.get("id") == target:
                            disliked.pop(i)
                            removed = True
                            break
                if not removed:
                    raise KeyError("track not in playlist")
                _sync_disliked_playlist(self._state)
                self._write_locked()
                playlist = self._find_playlist(playlist_id)
                return copy.deepcopy(playlist)
            playlist = self._find_playlist(playlist_id)
            tracks = playlist["tracks"]
            removed = False
            if index is not None:
                try:
                    at = int(index)
                except (TypeError, ValueError):
                    at = -1
                if 0 <= at < len(tracks) and (not target or tracks[at].get("id") == target):
                    tracks.pop(at)
                    removed = True
            if not removed:
                for i, track in enumerate(tracks):
                    if track.get("id") == target:
                        tracks.pop(i)
                        removed = True
                        break
            if not removed:
                raise KeyError("track not in playlist")
            self._refresh_playlist_meta(playlist)
            self._write_locked()
            return copy.deepcopy(playlist)

    def reorder_playlist(self, playlist_id: str, from_pos: Any, to_pos: Any) -> dict[str, Any]:
        if playlist_id == DISLIKED_PLAYLIST_ID:
            raise ValueError("Disliked Songs can not be reordered")
        with self._lock:
            playlist = self._find_playlist(playlist_id)
            tracks = playlist["tracks"]
            try:
                src, dst = int(from_pos), int(to_pos)
            except (TypeError, ValueError) as exc:
                raise ValueError("from and to must be numbers") from exc
            if not (0 <= src < len(tracks) and 0 <= dst < len(tracks)):
                raise ValueError("position out of range")
            track = tracks.pop(src)
            tracks.insert(dst, track)
            self._refresh_playlist_meta(playlist)
            self._write_locked()
            return copy.deepcopy(playlist)

    # ── Saved albums and artists ─────────────────────────────────────────────
    def toggle_album(self, raw_album: Any) -> tuple[dict[str, Any], bool]:
        if not isinstance(raw_album, dict):
            raise ValueError("album must be an object")
        album_id = str(raw_album.get("id") or "").strip()
        title = str(raw_album.get("title") or raw_album.get("name") or "").strip()
        if not album_id or not title:
            raise ValueError("album needs an id and a title")
        thumbnail = str(raw_album.get("thumbnail") or raw_album.get("thumbnailUrl") or "")[:1000]
        item = {
            "type": "album",
            "id": album_id[:128],
            "title": title[:300],
            "artist": str(raw_album.get("artist") or "")[:300],
            "artists": raw_album.get("artists") if isinstance(raw_album.get("artists"), list) else [],
            "thumbnail": thumbnail,
            "thumbnailUrl": thumbnail,
            "year": str(raw_album.get("year") or "")[:8],
            "trackCount": max(0, int(raw_album.get("trackCount") or 0)),
        }
        with self._lock:
            saved = self._state["savedAlbums"]
            existing = next((i for i, a in enumerate(saved) if a.get("id") == item["id"]), None)
            if existing is None:
                saved.insert(0, item)
                active = True
            else:
                saved.pop(existing)
                active = False
            self._write_locked()
            return copy.deepcopy(self._state), active

    def toggle_artist(self, raw_artist: Any) -> tuple[dict[str, Any], bool]:
        if not isinstance(raw_artist, dict):
            raise ValueError("artist must be an object")
        artist_id = str(raw_artist.get("id") or "").strip()
        name = str(raw_artist.get("title") or raw_artist.get("name") or "").strip()
        if not artist_id or not name:
            raise ValueError("artist needs an id and a name")
        item = {
            "type": "artist",
            "id": artist_id[:128],
            "title": name[:200],
            "name": name[:200],
            "thumbnail": str(raw_artist.get("thumbnail") or "")[:1000],
            "thumbnailUrl": str(raw_artist.get("thumbnail") or "")[:1000],
        }
        with self._lock:
            saved = self._state["savedArtists"]
            existing = next((i for i, a in enumerate(saved) if a.get("id") == artist_id), None)
            if existing is None:
                saved.insert(0, item)
                active = True
            else:
                saved.pop(existing)
                active = False
            self._write_locked()
            return copy.deepcopy(self._state), active

    # ── Recents and searches ─────────────────────────────────────────────────
    def add_recent(self, raw_track: Any, context: Any = None) -> dict[str, Any]:
        track = track_from_local(raw_track)
        with self._lock:
            recent = self._state["recent"]
            recent[:] = [t for t in recent if t.get("id") != track["id"]]
            track["playedAt"] = now_iso()
            if isinstance(context, dict) and context.get("title"):
                track["context"] = {
                    "type": str(context.get("type") or "")[:32],
                    "id": str(context.get("id") or "")[:128],
                    "title": str(context.get("title") or "")[:200],
                }
            recent.insert(0, track)
            del recent[MAX_RECENT:]
            self._write_locked()
            return copy.deepcopy(track)

    def add_recent_search(self, query: Any) -> list[str]:
        clean = " ".join(str(query or "").split())[:120]
        if not clean:
            return self.snapshot()["recentSearches"]
        with self._lock:
            searches = [s for s in self._state["recentSearches"] if s.casefold() != clean.casefold()]
            searches.insert(0, clean)
            self._state["recentSearches"] = searches[:MAX_SEARCHES]
            self._write_locked()
            return list(self._state["recentSearches"])

    def clear_recent_searches(self) -> None:
        with self._lock:
            self._state["recentSearches"] = []
            self._write_locked()

    # ── Player snapshot ──────────────────────────────────────────────────────
    def get_player(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._state["player"])

    def save_player(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError("player state must be an object")
        with self._lock:
            player = self._state["player"]
            tracks = raw.get("tracks")
            if isinstance(tracks, list):
                cleaned: list[dict[str, Any]] = []
                for raw_track in tracks[:500]:
                    try:
                        cleaned.append(track_from_local(raw_track))
                    except ValueError:
                        continue
                player["tracks"] = cleaned
                try:
                    index = int(raw.get("index", -1))
                except (TypeError, ValueError):
                    index = -1
                player["index"] = index if 0 <= index < max(len(cleaned), 1) else -1
                order = raw.get("order")
                if isinstance(order, list):
                    player["order"] = [
                        int(x)
                        for x in order
                        if isinstance(x, (int, float)) and 0 <= int(x) < len(cleaned)
                    ][:500]
            if isinstance(raw.get("shuffle"), bool):
                player["shuffle"] = raw["shuffle"]
            if raw.get("repeat") in ("off", "all", "one"):
                player["repeat"] = raw["repeat"]
            if isinstance(raw.get("source"), dict):
                player["source"] = {
                    "type": str(raw["source"].get("type") or "")[:32],
                    "id": str(raw["source"].get("id") or "")[:128],
                    "title": str(raw["source"].get("title") or "")[:200],
                }
            try:
                position = float(raw.get("position", player.get("position", 0)))
                player["position"] = min(max(position, 0.0), 24 * 3600.0)
            except (TypeError, ValueError):
                pass
            try:
                volume = float(raw.get("volume", player.get("volume", 0.8)))
                player["volume"] = min(max(volume, 0.0), 1.0)
            except (TypeError, ValueError):
                pass
            self._write_locked()
            return copy.deepcopy(player)

    # ── Local search ─────────────────────────────────────────────────────────
    def search_library(self, query: str) -> dict[str, Any]:
        with self._lock:
            state = copy.deepcopy(self._state)
        q = str(query or "").strip()
        if not q:
            return {
                "playlists": state["playlists"],
                "albums": state["savedAlbums"],
                "artists": state["savedArtists"],
                "tracks": state["liked"],
            }
        playlist_hits = search.rank(
            state["playlists"],
            q,
            fields=lambda p: [p.get("title") or p.get("name") or "", p.get("description") or ""],
        )
        album_hits = search.rank(state["savedAlbums"], q, fields=search.entity_fields)
        artist_hits = search.rank(state["savedArtists"], q, fields=search.entity_fields)
        # Search liked songs first, then recent plays not already in liked.
        seen: set[str] = set()
        track_pool: list[dict[str, Any]] = []
        for track in [*state["liked"], *state["recent"]]:
            tid = track.get("id")
            if tid and tid not in seen:
                seen.add(tid)
                track_pool.append(track)
        track_hits = search.rank(track_pool, q, fields=search.track_fields)
        return {
            "playlists": playlist_hits,
            "albums": album_hits,
            "artists": artist_hits,
            "tracks": track_hits,
        }
