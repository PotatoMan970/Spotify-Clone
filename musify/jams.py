"""Synchronized listening jams, hosted in memory by the Musify server.

A jam is a small room with a 6-character code. One member is the owner (the
person who started it); other members join with the code and may leave at any
time. The owner can remove guests from the room. Every member can add, remove
and reorder songs in the shared queue. Only the owner controls play, pause,
seek, next, previous and jumping to a track.

The server is the single clock. Each state view carries the revision, the
playing flag, a base position and the server's current time. Clients compute
the expected position locally and correct drift when they poll. The owner
leaving ends the jam.
"""

from __future__ import annotations

import copy
import math
import secrets
import threading
import time
from typing import Any, Callable

from .models import track_from_local

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 6
MAX_MEMBERS = 24
MAX_QUEUE = 500
MAX_NAME = 32
OWNER_TTL_MS = 600_000       # 10 minutes without any owner poll: end the jam
MEMBER_TTL_MS = 180_000      # 3 minutes without a guest poll: drop the guest
JAM_IDLE_TTL_MS = 12 * 3600 * 1000
ONLINE_WINDOW_MS = 15_000


class JamError(Exception):
    """An error with an HTTP status the server can send as JSON."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now_ms() -> int:
    return int(time.time() * 1000)


def _clean_name(value: Any, fallback: str) -> str:
    name = " ".join(str(value or "").split())
    return (name or fallback or "Listener")[:MAX_NAME]


def _track_duration(track: dict[str, Any]) -> float:
    try:
        value = float(track.get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, value)


def _clamp_position(track: dict[str, Any] | None, position: Any) -> float:
    try:
        value = float(position)
    except (TypeError, ValueError):
        value = 0.0
    if value != value or value in (float("inf"), float("-inf")):
        value = 0.0
    value = max(0.0, value)
    duration = _track_duration(track) if track else 0.0
    if duration > 0:
        value = min(value, max(0.0, duration - 0.05))
    return round(value, 3)


def _as_index(value: Any, label: str = "index") -> int:
    if isinstance(value, bool):
        raise JamError(400, f"{label} must be a number")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise JamError(400, f"{label} must be a number") from exc


def _as_position(value: Any) -> float:
    if isinstance(value, bool):
        raise JamError(400, "position must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise JamError(400, "position must be a number") from exc
    if not math.isfinite(number):
        raise JamError(400, "position must be a finite number")
    return number


class Jam:
    def __init__(self, code: str, owner: dict[str, Any], now_ms: int):
        self.code = code
        self.owner_id = owner["id"]
        self.created_at_ms = now_ms
        self.updated_at_ms = now_ms
        self.revision = 1
        self.queue: list[dict[str, Any]] = []
        self.index = -1
        self.playing = False
        self.base_position = 0.0
        self.members: dict[str, dict[str, Any]] = {owner["id"]: owner}
        self.member_order: list[str] = [owner["id"]]
        self.tokens: dict[str, str] = {owner["token"]: owner["id"]}

    def member(self, member_id: str) -> dict[str, Any]:
        return self.members[member_id]

    def current_track(self) -> dict[str, Any] | None:
        if 0 <= self.index < len(self.queue):
            return self.queue[self.index]
        return None

    def effective_position(self, now_ms: int) -> float:
        position = max(0.0, float(self.base_position or 0.0))
        track = self.current_track()
        if self.playing and track is not None:
            position += max(0, now_ms - self.updated_at_ms) / 1000.0
            duration = _track_duration(track)
            if duration > 0:
                position = min(position, duration)
        return round(max(0.0, position), 3)

    def settle(self, now_ms: int) -> float:
        """Freeze the running position at ``now_ms`` before a state change."""
        position = self.effective_position(now_ms)
        self.base_position = position
        self.updated_at_ms = now_ms
        return position


class JamManager:
    def __init__(self, *, clock: Callable[[], int] | None = None):
        self._clock = clock or _now_ms
        self._lock = threading.RLock()
        self._jams: dict[str, Jam] = {}

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _now(self) -> int:
        return int(self._clock())

    @staticmethod
    def normalize_code(value: Any) -> str:
        code = "".join(str(value or "").upper().split()).replace("-", "")
        if len(code) != CODE_LENGTH or any(ch not in CODE_ALPHABET for ch in code):
            return ""
        return code

    def _new_code_locked(self) -> str:
        for _ in range(200):
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if code not in self._jams:
                return code
        raise JamError(503, "No jam code is free right now. Try again.")

    @staticmethod
    def _member(name: str, *, role: str, now_ms: int) -> dict[str, Any]:
        return {
            "id": "m-" + secrets.token_hex(6),
            "name": name,
            "role": role,
            "token": secrets.token_urlsafe(24),
            "joined_at": now_ms,
            "last_seen": now_ms,
        }

    def _prune_locked(self, now_ms: int) -> None:
        for code in list(self._jams):
            jam = self._jams[code]
            if now_ms - jam.updated_at_ms > JAM_IDLE_TTL_MS:
                self._jams.pop(code, None)
                continue
            owner = jam.members.get(jam.owner_id)
            if owner and now_ms - int(owner.get("last_seen") or 0) > OWNER_TTL_MS:
                self._jams.pop(code, None)
                continue
            for member_id in list(jam.member_order):
                if member_id == jam.owner_id:
                    continue
                member = jam.members.get(member_id)
                if member and now_ms - int(member.get("last_seen") or 0) > MEMBER_TTL_MS:
                    self._remove_member_locked(jam, member_id)

    @staticmethod
    def _remove_member_locked(jam: Jam, member_id: str) -> None:
        member = jam.members.pop(member_id, None)
        if member:
            jam.tokens.pop(member.get("token"), None)
        if member_id in jam.member_order:
            jam.member_order.remove(member_id)

    def _get_locked(self, code: Any) -> Jam:
        normalized = self.normalize_code(code)
        jam = self._jams.get(normalized)
        if jam is None:
            raise JamError(404, "Jam not found. Check the 6-character code.")
        return jam

    def _auth_locked(self, code: Any, token: Any, *, owner_only: bool = False) -> tuple[Jam, dict[str, Any]]:
        jam = self._get_locked(code)
        value = str(token or "").strip()
        if not value:
            raise JamError(401, "Join the jam first. A jam token is required.")
        member_id = jam.tokens.get(value)
        member = jam.members.get(member_id) if member_id else None
        if member is None:
            raise JamError(401, "You are not in this jam.")
        if owner_only and member["id"] != jam.owner_id:
            raise JamError(403, "Only the jam owner can control playback.")
        return jam, member

    @staticmethod
    def _touch(member: dict[str, Any], now_ms: int) -> None:
        member["last_seen"] = now_ms

    def _view_locked(self, jam: Jam, viewer: dict[str, Any], now_ms: int) -> dict[str, Any]:
        owner = jam.members.get(jam.owner_id)
        members = []
        for member_id in jam.member_order:
            member = jam.members.get(member_id)
            if not member:
                continue
            members.append({
                "id": member["id"],
                "name": member["name"],
                "role": member["role"],
                "online": now_ms - int(member.get("last_seen") or 0) <= ONLINE_WINDOW_MS,
                "joinedAt": member["joined_at"],
            })
        track = jam.current_track()
        return {
            "code": jam.code,
            "owner": {"id": jam.owner_id, "name": owner["name"] if owner else "Owner"},
            "you": {
                "id": viewer["id"],
                "name": viewer["name"],
                "role": viewer["role"],
            },
            "members": members,
            "queue": copy.deepcopy(jam.queue),
            "index": jam.index,
            "track": copy.deepcopy(track) if track else None,
            "playing": jam.playing,
            "position": jam.effective_position(now_ms),
            "duration": _track_duration(track) if track else 0.0,
            "revision": jam.revision,
            "serverNow": now_ms,
            "updatedAt": jam.updated_at_ms,
            "createdAt": jam.created_at_ms,
        }

    @staticmethod
    def _parse_tracks(raw: Any, *, allow_many: bool) -> list[dict[str, Any]]:
        if isinstance(raw, list):
            items = raw
        elif isinstance(raw, dict):
            items = [raw]
        else:
            raise JamError(400, "track or tracks is required")
        if items and not allow_many and len(items) > 1:
            # A single add may still carry a list through tracks; accepting it is harmless.
            pass
        tracks: list[dict[str, Any]] = []
        for item in items:
            try:
                tracks.append(track_from_local(item))
            except ValueError as exc:
                raise JamError(400, str(exc)) from exc
        return tracks

    def _bump_locked(self, jam: Jam, now_ms: int) -> None:
        jam.revision += 1
        jam.updated_at_ms = now_ms

    # ── Sessions ─────────────────────────────────────────────────────────────
    def create(self, name: Any = "Host") -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            self._prune_locked(now_ms)
            code = self._new_code_locked()
            owner = self._member(_clean_name(name, "Host"), role="owner", now_ms=now_ms)
            jam = Jam(code, owner, now_ms)
            self._jams[code] = jam
            view = self._view_locked(jam, owner, now_ms)
            return {
                "jam": view,
                "code": code,
                "token": owner["token"],
                "memberId": owner["id"],
                "role": "owner",
            }

    def join(self, code: Any, name: Any = "Guest") -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            self._prune_locked(now_ms)
            jam = self._get_locked(code)
            if len(jam.members) >= MAX_MEMBERS:
                raise JamError(409, "This jam is full.")
            guest = self._member(_clean_name(name, "Guest"), role="guest", now_ms=now_ms)
            jam.members[guest["id"]] = guest
            jam.member_order.append(guest["id"])
            jam.tokens[guest["token"]] = guest["id"]
            jam.revision += 1
            jam.updated_at_ms = now_ms
            view = self._view_locked(jam, guest, now_ms)
            return {
                "jam": view,
                "code": jam.code,
                "token": guest["token"],
                "memberId": guest["id"],
                "role": "guest",
            }

    def state(self, code: Any, token: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token)
            # A poll proves this member is still present; touch before pruning so
            # a background tab or a phone waking up is not dropped.
            self._touch(member, now_ms)
            self._prune_locked(now_ms)
            jam = self._get_locked(code)
            member = jam.members.get(member["id"])
            if member is None:
                raise JamError(401, "You are not in this jam.")
            return self._view_locked(jam, member, now_ms)

    def leave(self, code: Any, token: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token)
            if member["id"] == jam.owner_id:
                self._jams.pop(jam.code, None)
                return {"ended": True, "left": True, "code": jam.code}
            self._remove_member_locked(jam, member["id"])
            jam.revision += 1
            jam.updated_at_ms = now_ms
            return {"ended": False, "left": True, "code": jam.code}

    def end(self, code: Any, token: Any) -> dict[str, Any]:
        with self._lock:
            jam, _member = self._auth_locked(code, token, owner_only=True)
            self._jams.pop(jam.code, None)
            return {"ended": True, "code": jam.code}

    def kick(self, code: Any, token: Any, member_id: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token)
            if member["id"] != jam.owner_id:
                raise JamError(403, "Only the jam owner can remove listeners.")
            target_id = str(member_id or "").strip()
            if not target_id:
                raise JamError(400, "memberId is required")
            if target_id == jam.owner_id:
                raise JamError(400, "The jam owner cannot be removed.")
            if target_id not in jam.members:
                raise JamError(404, "That listener is not in this jam.")
            self._touch(member, now_ms)
            jam.settle(now_ms)
            self._remove_member_locked(jam, target_id)
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    # ── Queue (all members) ──────────────────────────────────────────────────
    def add_tracks(self, code: Any, token: Any, raw_tracks: Any, index: Any = None) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token)
            tracks = self._parse_tracks(raw_tracks, allow_many=True)
            if not tracks:
                raise JamError(400, "No tracks were given.")
            if len(jam.queue) + len(tracks) > MAX_QUEUE:
                raise JamError(400, f"This jam queue is limited to {MAX_QUEUE} songs.")
            self._touch(member, now_ms)
            was_empty = not jam.queue
            had_current = jam.index >= 0 and jam.index < len(jam.queue)
            jam.settle(now_ms)
            if index is None:
                at = len(jam.queue)
            else:
                at = max(0, min(len(jam.queue), _as_index(index, "index")))
            jam.queue[at:at] = tracks
            if was_empty:
                jam.index = 0
                jam.base_position = 0.0
                jam.playing = False
            elif had_current and at <= jam.index:
                jam.index += len(tracks)
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def remove(self, code: Any, token: Any, index: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token)
            at = _as_index(index, "index")
            if not (0 <= at < len(jam.queue)):
                raise JamError(400, "index out of range")
            self._touch(member, now_ms)
            was_current = at == jam.index
            jam.settle(now_ms)
            jam.queue.pop(at)
            if not jam.queue:
                jam.index = -1
                jam.base_position = 0.0
                jam.playing = False
            elif at < jam.index:
                jam.index -= 1
            elif was_current:
                jam.index = min(at, len(jam.queue) - 1)
                jam.base_position = 0.0
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def move(self, code: Any, token: Any, from_index: Any, to_index: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token)
            source = _as_index(from_index, "from")
            target = _as_index(to_index, "to")
            if not (0 <= source < len(jam.queue)) or not (0 <= target < len(jam.queue)):
                raise JamError(400, "position out of range")
            if source == target:
                return self._view_locked(jam, member, now_ms)
            self._touch(member, now_ms)
            jam.settle(now_ms)
            current = jam.index
            track = jam.queue.pop(source)
            jam.queue.insert(target, track)
            if current == source:
                current = target
            elif source < current <= target:
                current -= 1
            elif target <= current < source:
                current += 1
            jam.index = current
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def replace_queue(
        self,
        code: Any,
        token: Any,
        raw_tracks: Any,
        *,
        index: Any = 0,
        playing: Any = True,
        position: Any = 0,
    ) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            if isinstance(raw_tracks, dict) and isinstance(raw_tracks.get("tracks"), list):
                raw_tracks = raw_tracks.get("tracks")
            tracks = self._parse_tracks(raw_tracks or [], allow_many=True)
            if len(tracks) > MAX_QUEUE:
                raise JamError(400, f"This jam queue is limited to {MAX_QUEUE} songs.")
            self._touch(member, now_ms)
            jam.settle(now_ms)
            jam.queue = tracks
            if not tracks:
                jam.index = -1
                jam.base_position = 0.0
                jam.playing = False
            else:
                at = max(0, min(len(tracks) - 1, _as_index(index if index is not None else 0, "index")))
                jam.index = at
                jam.playing = bool(playing)
                jam.base_position = _clamp_position(tracks[at], position) if playing else _clamp_position(tracks[at], position)
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    # ── Playback (owner only) ────────────────────────────────────────────────
    def play(self, code: Any, token: Any, position: Any = None) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            if not jam.queue:
                raise JamError(400, "The queue is empty. Add a song first.")
            self._touch(member, now_ms)
            current = jam.settle(now_ms)
            if jam.index < 0 or jam.index >= len(jam.queue):
                jam.index = 0
            track = jam.current_track()
            if position is not None:
                position = _as_position(position)
            jam.base_position = _clamp_position(track, position) if position is not None else _clamp_position(track, current)
            duration = _track_duration(track) if track else 0.0
            if duration > 0 and jam.base_position >= max(0.0, duration - 0.25):
                jam.base_position = 0.0
            jam.playing = True
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def pause(self, code: Any, token: Any, position: Any = None) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            self._touch(member, now_ms)
            current = jam.settle(now_ms)
            track = jam.current_track()
            if position is not None:
                jam.base_position = _clamp_position(track, _as_position(position))
            elif track is not None:
                jam.base_position = _clamp_position(track, current)
            jam.playing = False
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def seek(self, code: Any, token: Any, position: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            if jam.index < 0 or jam.current_track() is None:
                raise JamError(400, "The queue is empty. Add a song first.")
            self._touch(member, now_ms)
            jam.settle(now_ms)
            jam.base_position = _clamp_position(jam.current_track(), _as_position(position))
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def next(self, code: Any, token: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            if not jam.queue:
                raise JamError(400, "The queue is empty. Add a song first.")
            self._touch(member, now_ms)
            current = jam.settle(now_ms)
            if jam.index + 1 < len(jam.queue):
                jam.index += 1
                jam.base_position = 0.0
            elif jam.index < 0 or jam.index >= len(jam.queue):
                jam.index = 0
                jam.base_position = 0.0
            else:
                # Last track: stop at the end instead of wrapping.
                track = jam.current_track()
                duration = _track_duration(track) if track else 0.0
                jam.base_position = duration if duration > 0 else current
                jam.playing = False
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def prev(self, code: Any, token: Any) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            if not jam.queue:
                raise JamError(400, "The queue is empty. Add a song first.")
            self._touch(member, now_ms)
            current = jam.settle(now_ms)
            if current > 3.5 or jam.index <= 0:
                jam.base_position = 0.0
            else:
                jam.index -= 1
                jam.base_position = 0.0
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    def jump(self, code: Any, token: Any, index: Any, *, playing: Any = True) -> dict[str, Any]:
        with self._lock:
            now_ms = self._now()
            jam, member = self._auth_locked(code, token, owner_only=True)
            if not jam.queue:
                raise JamError(400, "The queue is empty. Add a song first.")
            at = _as_index(index, "index")
            if not (0 <= at < len(jam.queue)):
                raise JamError(400, "index out of range")
            self._touch(member, now_ms)
            jam.settle(now_ms)
            jam.index = at
            jam.base_position = 0.0
            jam.playing = bool(playing)
            self._bump_locked(jam, now_ms)
            return self._view_locked(jam, member, now_ms)

    # ── Introspection ────────────────────────────────────────────────────────
    def active_count(self) -> int:
        with self._lock:
            return len(self._jams)
