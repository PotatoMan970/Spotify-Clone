"""Family profiles for Musify.

One Musify server can be shared by several people. Each account (profile) has
its own library state, play queue and downloaded songs, stored under
``data/accounts/<account id>/``. A small ``accounts.json`` lists the profiles.

Existing single-user data in ``data/state.json`` is moved into a default
account named "You" the first time this module runs. Accounts can have a
password hash; sign-in sessions live in ``musify.auth``. Older accounts with
no password can still sign in locally with just their name.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .store import LibraryStore

ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
DEFAULT_ACCOUNT_ID = "default"
DEFAULT_ACCOUNT_NAME = "You"
MAX_ACCOUNTS = 20
MAX_NAME_LENGTH = 40
MIN_PASSWORD_LENGTH = 4
MAX_PASSWORD_LENGTH = 128
PBKDF2_ITERATIONS = 200_000


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def clean_name(value: Any) -> str:
    name = " ".join(str(value or "").split())
    if not name:
        raise ValueError("account name is required")
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"account name must be {MAX_NAME_LENGTH} characters or fewer")
    return name


def clean_password(value: Any) -> str:
    password = str(value or "")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"password must be {MAX_PASSWORD_LENGTH} characters or fewer")
    return password


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password_hash(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def public_account(account: dict[str, Any]) -> dict[str, Any]:
    view = {key: copy.deepcopy(value) for key, value in account.items() if key != "passwordHash"}
    view["hasPassword"] = bool(account.get("passwordHash"))
    return view


class AccountManager:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.root = self.data_dir / "accounts"
        self.index_path = self.root / "accounts.json"
        self.legacy_state_path = self.data_dir / "state.json"
        self._lock = threading.RLock()
        self._accounts: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._default_id = DEFAULT_ACCOUNT_ID
        self._stores: dict[str, LibraryStore] = {}
        self._load()

    # ── Persistence of the account list ──────────────────────────────────────
    def _save_index_locked(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "defaultId": self._default_id,
            "accounts": [self._accounts[account_id] for account_id in self._order],
        }
        temp = self.index_path.with_name(f".{self.index_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with temp.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, self.index_path)

    def _load(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        first_run = not self.index_path.exists()
        accounts: list[dict[str, Any]] = []
        default_id: str | None = None
        if not first_run:
            try:
                raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = None
            if isinstance(raw, dict):
                seen: set[str] = set()
                for entry in raw.get("accounts") or []:
                    if not isinstance(entry, dict):
                        continue
                    account_id = entry.get("id")
                    if not isinstance(account_id, str) or not ACCOUNT_ID_RE.fullmatch(account_id) or account_id in seen:
                        continue
                    try:
                        name = clean_name(entry.get("name"))
                    except ValueError:
                        name = "Profile"
                    seen.add(account_id)
                    account = {
                        "id": account_id,
                        "name": name,
                        "createdAt": str(entry.get("createdAt") or now_iso()),
                    }
                    stored_hash = entry.get("passwordHash")
                    if isinstance(stored_hash, str) and stored_hash.startswith("pbkdf2_sha256$"):
                        account["passwordHash"] = stored_hash
                    accounts.append(account)
                candidate = raw.get("defaultId")
                if isinstance(candidate, str) and candidate in seen:
                    default_id = candidate
        if not accounts:
            accounts = [{"id": DEFAULT_ACCOUNT_ID, "name": DEFAULT_ACCOUNT_NAME, "createdAt": now_iso()}]
            default_id = DEFAULT_ACCOUNT_ID
        if default_id is None:
            default_id = accounts[0]["id"]
        self._accounts = {account["id"]: account for account in accounts}
        self._order = [account["id"] for account in accounts]
        self._default_id = default_id
        self._save_index_locked()

        # Upgrade a single-user data/state.json into the default profile.
        if first_run and self.legacy_state_path.exists():
            target_dir = self.account_dir(self._default_id)
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / "state.json"
            if not target.exists():
                try:
                    os.replace(self.legacy_state_path, target)
                except OSError:
                    try:
                        shutil.copy2(self.legacy_state_path, target)
                        self.legacy_state_path.unlink()
                    except OSError:
                        pass

    # ── Public account operations ────────────────────────────────────────────
    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            return [public_account(self._accounts[account_id]) for account_id in self._order]

    def default_id(self) -> str:
        with self._lock:
            return self._default_id

    def payload(self) -> dict[str, Any]:
        return {"accounts": self.list_accounts(), "defaultId": self.default_id()}

    def exists(self, account_id: str | None) -> bool:
        with self._lock:
            return bool(account_id) and account_id in self._accounts

    def resolve(self, account_id: str | None) -> str:
        """Return a valid account id. Missing uses the default; unknown raises KeyError."""
        with self._lock:
            if not account_id:
                return self._default_id
            if account_id not in self._accounts:
                raise KeyError("account not found")
            return account_id

    def get(self, account_id: str) -> dict[str, Any]:
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            return public_account(self._accounts[account_id])

    def find(self, identifier: Any) -> dict[str, Any] | None:
        """Find a public account by id or by name (case-insensitive)."""
        text = str(identifier or "").strip()
        if not text:
            return None
        with self._lock:
            if text in self._accounts:
                return public_account(self._accounts[text])
            folded = text.casefold()
            for account_id in self._order:
                if self._accounts[account_id]["name"].casefold() == folded:
                    return public_account(self._accounts[account_id])
        return None

    def has_password(self, account_id: str) -> bool:
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            return bool(self._accounts[account_id].get("passwordHash"))

    def verify_password(self, account_id: str, password: Any) -> bool:
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            stored = self._accounts[account_id].get("passwordHash")
            if not isinstance(stored, str) or not stored:
                return False
            return verify_password_hash(str(password or ""), stored)

    def set_password(self, account_id: str, password: Any) -> dict[str, Any]:
        clean = clean_password(password)
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            self._accounts[account_id]["passwordHash"] = hash_password(clean)
            self._save_index_locked()
            return public_account(self._accounts[account_id])

    def create(self, value: Any, password: Any = None) -> dict[str, Any]:
        name = clean_name(value)
        password_hash = None
        if password is not None and str(password) != "":
            password_hash = hash_password(clean_password(password))
        with self._lock:
            if len(self._order) >= MAX_ACCOUNTS:
                raise ValueError(f"Musify supports at most {MAX_ACCOUNTS} accounts")
            if any(self._accounts[account_id]["name"].casefold() == name.casefold() for account_id in self._order):
                raise ValueError("an account with that name already exists")
            account_id = f"acc-{uuid.uuid4().hex[:10]}"
            while account_id in self._accounts:
                account_id = f"acc-{uuid.uuid4().hex[:10]}"
            account: dict[str, Any] = {"id": account_id, "name": name, "createdAt": now_iso()}
            if password_hash:
                account["passwordHash"] = password_hash
            self._accounts[account_id] = account
            self._order.append(account_id)
            self.account_dir(account_id).mkdir(parents=True, exist_ok=True)
            self._save_index_locked()
            return public_account(account)

    def rename(self, account_id: str, value: Any) -> dict[str, Any]:
        name = clean_name(value)
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            if any(
                other != account_id and self._accounts[other]["name"].casefold() == name.casefold()
                for other in self._order
            ):
                raise ValueError("an account with that name already exists")
            self._accounts[account_id]["name"] = name
            self._save_index_locked()
            return public_account(self._accounts[account_id])

    def delete(self, account_id: str) -> None:
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            if len(self._order) <= 1:
                raise ValueError("you cannot delete the only profile")
            self._order.remove(account_id)
            self._accounts.pop(account_id, None)
            self._stores.pop(account_id, None)
            if self._default_id == account_id:
                self._default_id = self._order[0]
            self._save_index_locked()
            shutil.rmtree(self.account_dir(account_id), ignore_errors=True)

    # ── Per-account storage ──────────────────────────────────────────────────
    def account_dir(self, account_id: str) -> Path:
        return self.root / account_id

    def store_for(self, account_id: str) -> LibraryStore:
        with self._lock:
            if account_id not in self._accounts:
                raise KeyError("account not found")
            store = self._stores.get(account_id)
            if store is None:
                store = LibraryStore(self.account_dir(account_id) / "state.json")
                self._stores[account_id] = store
            return store
