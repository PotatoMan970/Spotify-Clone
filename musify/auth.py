"""Server-side sign-in sessions for Musify accounts.

Each device gets its own long-lived session token. The browser keeps the token
in an HttpOnly cookie; the CLI keeps it in its local state file and sends it in
the ``X-Musify-Session`` header. Sessions are persisted in
``data/sessions.json`` so sign-ins survive a server restart, and one account
can have several sessions at the same time (desktop and phone together).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .accounts import AccountManager

COOKIE_NAME = "musify_session"
SESSION_TTL_SECONDS = 90 * 24 * 3600
SESSION_RENEW_AFTER_SECONDS = 24 * 3600
SESSION_TOUCH_AFTER_SECONDS = 60
MAX_SESSIONS_PER_ACCOUNT = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class SessionManager:
    def __init__(self, accounts: AccountManager, path: Path | None = None):
        self.accounts = accounts
        self.path = Path(path) if path is not None else accounts.data_dir / "sessions.json"
        self._lock = threading.RLock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._load()

    # ── Persistence ──────────────────────────────────────────────────────────
    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _prune_locked(self, now: datetime) -> bool:
        changed = False
        for key in list(self._sessions):
            entry = self._sessions.get(key)
            expires = _parse_time(entry.get("expiresAt")) if isinstance(entry, dict) else None
            account_id = entry.get("accountId") if isinstance(entry, dict) else None
            if not isinstance(entry, dict) or expires is None or expires <= now or not self.accounts.exists(account_id):
                self._sessions.pop(key, None)
                changed = True
        return changed

    def _load(self) -> None:
        raw: Any = None
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        sessions: dict[str, dict[str, Any]] = {}
        items = raw.get("sessions") if isinstance(raw, dict) else None
        if isinstance(items, dict):
            for key, entry in items.items():
                if not isinstance(key, str) or len(key) != 64 or not isinstance(entry, dict):
                    continue
                account_id = entry.get("accountId")
                if not isinstance(account_id, str) or not self.accounts.exists(account_id):
                    continue
                sessions[key] = {
                    "accountId": account_id,
                    "createdAt": str(entry.get("createdAt") or ""),
                    "lastSeenAt": str(entry.get("lastSeenAt") or entry.get("createdAt") or ""),
                    "expiresAt": str(entry.get("expiresAt") or ""),
                }
        self._sessions = sessions
        with self._lock:
            changed = self._prune_locked(_now())
        if changed:
            with self._lock:
                self._save_locked()

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "sessions": self._sessions}
        temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    # ── Session operations ───────────────────────────────────────────────────
    def create(self, account_id: str) -> str:
        if not self.accounts.exists(account_id):
            raise KeyError("account not found")
        token = secrets.token_urlsafe(32)
        key = self._key(token)
        now = _now()
        with self._lock:
            self._prune_locked(now)
            existing = [
                (other_key, other)
                for other_key, other in self._sessions.items()
                if other.get("accountId") == account_id
            ]
            existing.sort(key=lambda pair: str(pair[1].get("lastSeenAt") or ""))
            while len(existing) >= MAX_SESSIONS_PER_ACCOUNT:
                old_key, _old = existing.pop(0)
                self._sessions.pop(old_key, None)
            self._sessions[key] = {
                "accountId": account_id,
                "createdAt": _iso(now),
                "lastSeenAt": _iso(now),
                "expiresAt": _iso(now + timedelta(seconds=SESSION_TTL_SECONDS)),
            }
            self._save_locked()
        return token

    def resolve(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        key = self._key(token)
        now = _now()
        with self._lock:
            entry = self._sessions.get(key)
            if not isinstance(entry, dict):
                return None
            expires = _parse_time(entry.get("expiresAt"))
            if expires is None or expires <= now or not self.accounts.exists(entry.get("accountId")):
                self._sessions.pop(key, None)
                self._save_locked()
                return None
            last_seen = _parse_time(entry.get("lastSeenAt")) or now
            if (now - last_seen).total_seconds() >= SESSION_TOUCH_AFTER_SECONDS:
                entry["lastSeenAt"] = _iso(now)
                if expires - now < timedelta(seconds=SESSION_TTL_SECONDS - SESSION_RENEW_AFTER_SECONDS):
                    entry["expiresAt"] = _iso(now + timedelta(seconds=SESSION_TTL_SECONDS))
                self._save_locked()
            return dict(entry)

    def delete(self, token: str | None) -> bool:
        if not token:
            return False
        key = self._key(token)
        with self._lock:
            existed = self._sessions.pop(key, None) is not None
            if existed:
                self._save_locked()
            return existed

    def delete_for_account(self, account_id: str) -> int:
        with self._lock:
            keys = [key for key, entry in self._sessions.items() if entry.get("accountId") == account_id]
            for key in keys:
                self._sessions.pop(key, None)
            if keys:
                self._save_locked()
            return len(keys)

    def count_for_account(self, account_id: str) -> int:
        with self._lock:
            self._prune_locked(_now())
            return sum(1 for entry in self._sessions.values() if entry.get("accountId") == account_id)
