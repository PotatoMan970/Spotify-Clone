"""Musify command line interface.

Everything the browser can do is available here for scripts and tools. Use
``--json`` for machine-readable output, ``--account`` to pick a profile and
``--url`` (or ``MUSIFY_URL``) to point at a running server.

Examples::

    python cli.py health --json
    python cli.py search "daft punk" --json
    python cli.py lyrics _vOcbrUsmjM --json
    python cli.py jam host --json
    python cli.py jam join ABC234 --json
    python cli.py jam state --json
    python cli.py jam add '{"id": "VIDEO_ID", "title": "Song", "artist": "Artist"}'
    python cli.py jam move 1 0
    python cli.py jam play --position 12.5
    python cli.py api GET /api/library --json
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

from . import __version__
from .auth import COOKIE_NAME

DEFAULT_URL = "http://127.0.0.1:8123"
GLOBAL_VALUE_OPTS = ("--url", "--account", "--token", "--code", "--state-file")
GLOBAL_BOOL_OPTS = ("--json",)
NO_OUTPUT = object()


class CliError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status


# ── Small helpers ────────────────────────────────────────────────────────────
def fmt_time(seconds: Any) -> str:
    total = max(0, int(float(seconds or 0)))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def track_line(track: dict[str, Any]) -> str:
    if not isinstance(track, dict):
        return str(track)
    title = track.get("title") or track.get("name") or "Untitled"
    artist = track.get("artist") or track.get("artistLine") or ""
    if not artist:
        artists = track.get("artists") or []
        if isinstance(artists, list):
            artist = ", ".join(str(a.get("name")) for a in artists if isinstance(a, dict) and a.get("name"))
    duration = track.get("duration")
    parts = [str(title)]
    if artist:
        parts.append(str(artist))
    if duration:
        parts.append(fmt_time(duration))
    if track.get("id"):
        parts.append(f"[{track['id']}]")
    return " — ".join(parts[:2]) + (f" · {' · '.join(parts[2:])}" if len(parts) > 2 else "")


def print_tracks(tracks: Any, indent: str = "  ") -> list[str]:
    if not isinstance(tracks, list):
        return []
    return [f"{indent}{track_line(track)}" for track in tracks if isinstance(track, dict)]


def load_json_arg(value: str, label: str = "JSON") -> Any:
    text = str(value or "")
    if text == "-":
        text = sys.stdin.read()
    elif text.startswith("@"):
        try:
            text = Path(text[1:]).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError(f"Could not read {label} file: {exc}") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise CliError(f"{label} must be JSON, @file.json, or - for stdin.") from exc


def load_track_arg(value: str) -> dict[str, Any]:
    data = load_json_arg(value, "track")
    if isinstance(data, dict) and isinstance(data.get("track"), dict):
        data = data["track"]
    if not isinstance(data, dict) or not data.get("id"):
        raise CliError("track JSON needs an id (and a title).")
    return data


def load_tracks_args(values: list[str]) -> list[dict[str, Any]]:
    tracks: list[dict[str, Any]] = []
    for value in values:
        data = load_json_arg(value, "track")
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict) and isinstance(data.get("tracks"), list):
            items = data["tracks"]
        else:
            items = [data]
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                raise CliError("every track needs an id and a title.")
            tracks.append(item)
    return tracks


def extract_globals(argv: list[str]) -> tuple[dict[str, Any], list[str]]:
    opts: dict[str, Any] = {"json": False}
    rest: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in GLOBAL_BOOL_OPTS:
            opts[arg[2:].replace("-", "_")] = True
            index += 1
            continue
        matched = False
        for opt in GLOBAL_VALUE_OPTS:
            if arg == opt:
                if index + 1 >= len(argv):
                    raise CliError(f"{opt} needs a value.")
                opts[opt[2:].replace("-", "_")] = argv[index + 1]
                index += 2
                matched = True
                break
            if arg.startswith(opt + "="):
                opts[opt[2:].replace("-", "_")] = arg[len(opt) + 1:]
                index += 1
                matched = True
                break
        if matched:
            continue
        rest.append(arg)
        index += 1
    return opts, rest


# ── Saved CLI state (default profile, jam codes/tokens) ─────────────────────
def state_path_for(opts: dict[str, Any]) -> Path:
    value = opts.get("state_file") or os.environ.get("MUSIFY_CLI_STATE")
    if value:
        return Path(value).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "musify" / "cli.json"


def load_cli_state(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw.setdefault("defaultAccount", "")
            raw.setdefault("sessions", {})
            raw.setdefault("activeJam", {})
            raw.setdefault("jams", {})
            return raw
    except (OSError, ValueError):
        pass
    return {"defaultAccount": "", "sessions": {}, "activeJam": {}, "jams": {}}


def save_cli_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(temp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(temp, path)


def jam_storage_key(url: str, account_id: str, code: str) -> str:
    return f"{url}|{account_id}|{code.upper()}"


def active_jam_key(url: str, account_id: str) -> str:
    return f"{url}|{account_id}"


# ── HTTP client ──────────────────────────────────────────────────────────────
class Client:
    def __init__(self, url: str, *, account: str | None = None, token: str | None = None, timeout: float = 60.0):
        clean = str(url or DEFAULT_URL).strip().rstrip("/")
        if not clean.startswith(("http://", "https://")):
            clean = "http://" + clean
        self.url = clean
        self.account = account
        self.token = token
        self.session: str | None = None
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: dict[str, Any] | None = None,
        token: str | None = None,
        account: bool = True,
        timeout: float | None = None,
    ) -> Any:
        target = path if path.startswith("/") else "/" + path
        if params:
            clean_params = {key: str(value) for key, value in params.items() if value is not None and value != ""}
            if clean_params:
                target += ("&" if "?" in target else "?") + urlparse.urlencode(clean_params)
        headers = {"Accept": "application/json"}
        if self.session:
            headers["X-Musify-Session"] = self.session
        if account and self.account:
            headers["X-Musify-Account"] = self.account
        token_value = token if token is not None else self.token
        if token_value:
            headers["X-Jam-Token"] = token_value
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        http_request = urlrequest.Request(self.url + target, data=data, headers=headers, method=method.upper())
        try:
            with urlrequest.urlopen(http_request, timeout=timeout or self.timeout) as response:
                raw = response.read()
                status = response.status
                for header_value in response.headers.get_all("Set-Cookie") or []:
                    first = header_value.split(";", 1)[0].strip()
                    if first.startswith(COOKIE_NAME + "="):
                        value = first[len(COOKIE_NAME) + 1:].strip()
                        self.session = value or None
        except urlerror.HTTPError as exc:
            raw = b""
            try:
                raw = exc.read()
            finally:
                exc.close()
            message = f"Request failed ({exc.code})."
            try:
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict) and parsed.get("error"):
                    message = str(parsed["error"])
            except (ValueError, UnicodeDecodeError):
                pass
            raise CliError(message, exc.code) from exc
        except (urlerror.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise CliError(f"Could not reach Musify at {self.url}: {reason}") from exc
        if not raw:
            return {"ok": True, "status": status}
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return raw.decode("utf-8", errors="replace")


class Context:
    def __init__(self, opts: dict[str, Any]):
        self.opts = opts
        self.url = str(opts.get("url") or os.environ.get("MUSIFY_URL") or DEFAULT_URL).strip().rstrip("/")
        if not self.url.startswith(("http://", "https://")):
            self.url = "http://" + self.url
        self.state_path = state_path_for(opts)
        self.cli_state = load_cli_state(self.state_path)
        self.client = Client(self.url)
        saved_session = (self.cli_state.get("sessions") or {}).get(self.url)
        self.client.session = str(saved_session) if saved_session else None
        self.account_id = ""
        self.account_name = ""

    def save_state(self) -> None:
        try:
            save_cli_state(self.state_path, self.cli_state)
        except OSError as exc:
            raise CliError(f"Could not save CLI state at {self.state_path}: {exc}") from exc

    def sync_session(self) -> None:
        sessions = self.cli_state.setdefault("sessions", {})
        if self.client.session:
            if sessions.get(self.url) != self.client.session:
                sessions[self.url] = self.client.session
                self.save_state()
        elif self.url in sessions:
            sessions.pop(self.url, None)
            self.save_state()

    def resolve_account(self) -> None:
        explicit = str(self.opts.get("account") or os.environ.get("MUSIFY_ACCOUNT") or "").strip()
        if not explicit and self.client.session:
            session = self.client.request("GET", "/api/auth/session", account=False)
            self.sync_session()
            account = session.get("account") if isinstance(session, dict) else None
            if isinstance(account, dict) and account.get("id"):
                self.account_id = str(account.get("id"))
                self.account_name = str(account.get("name") or self.account_id)
                self.client.account = self.account_id
                return
        data = self.client.request("GET", "/api/accounts", account=False)
        accounts = data.get("accounts") if isinstance(data, dict) else None
        if not isinstance(accounts, list) or not accounts:
            raise CliError("The server has no profiles.")
        saved_default = str(self.cli_state.get("defaultAccount") or "").strip()
        requested = explicit or saved_default
        chosen = None
        if requested:
            text = requested
            chosen = next((a for a in accounts if isinstance(a, dict) and a.get("id") == text), None)
            if chosen is None:
                folded = text.casefold()
                chosen = next(
                    (a for a in accounts if isinstance(a, dict) and str(a.get("name") or "").casefold() == folded),
                    None,
                )
            if chosen is None and explicit:
                names = ", ".join(f"{a.get('name')} ({a.get('id')})" for a in accounts if isinstance(a, dict))
                raise CliError(f"Profile '{explicit}' not found. Profiles: {names}")
            if chosen is None and saved_default and saved_default == requested:
                # Saved default was deleted; fall back to the server default.
                self.cli_state["defaultAccount"] = ""
        if chosen is None:
            default_id = data.get("defaultId") if isinstance(data, dict) else None
            chosen = next((a for a in accounts if isinstance(a, dict) and a.get("id") == default_id), None) or accounts[0]
        self.account_id = str(chosen.get("id"))
        self.account_name = str(chosen.get("name") or self.account_id)
        self.client.account = self.account_id

    def jam_code(self) -> str:
        code = self.opts.get("code") or os.environ.get("MUSIFY_JAM_CODE") or ""
        if not code:
            code = str((self.cli_state.get("activeJam") or {}).get(active_jam_key(self.url, self.account_id)) or "")
        code = "".join(str(code).upper().split()).replace("-", "")
        if not code:
            raise CliError("No jam code. Pass --code CODE, or run `jam host` or `jam join CODE` first.")
        return code

    def jam_token(self, code: str) -> str:
        if self.opts.get("token"):
            return str(self.opts["token"])
        env_token = os.environ.get("MUSIFY_JAM_TOKEN")
        if env_token:
            return env_token
        entry = (self.cli_state.get("jams") or {}).get(jam_storage_key(self.url, self.account_id, code))
        if isinstance(entry, dict) and entry.get("token"):
            return str(entry["token"])
        raise CliError(f"No saved token for jam {code}. Pass --token TOKEN, or run `jam join {code}` first.")

    def remember_jam(self, session: dict[str, Any]) -> None:
        code = str(session.get("code") or "").upper()
        token = session.get("token")
        if not code or not token:
            return
        jams = self.cli_state.setdefault("jams", {})
        jams[jam_storage_key(self.url, self.account_id, code)] = {
            "token": str(token),
            "memberId": session.get("memberId") or "",
            "role": session.get("role") or "",
        }
        self.cli_state.setdefault("activeJam", {})[active_jam_key(self.url, self.account_id)] = code
        self.save_state()

    def forget_jam(self, code: str) -> None:
        (self.cli_state.get("jams") or {}).pop(jam_storage_key(self.url, self.account_id, code), None)
        active = self.cli_state.get("activeJam") or {}
        key = active_jam_key(self.url, self.account_id)
        if active.get(key) == code:
            active.pop(key, None)
        self.save_state()

    def jam_request(self, method: str, path: str, *, code: str, body: Any = None) -> Any:
        return self.client.request(method, path, body=body, token=self.jam_token(code))


# ── Output formatters ────────────────────────────────────────────────────────
def format_jam(jam: dict[str, Any]) -> str:
    if not isinstance(jam, dict):
        return str(jam)
    lines = []
    code = jam.get("code") or "?"
    you = jam.get("you") if isinstance(jam.get("you"), dict) else {}
    owner = jam.get("owner") if isinstance(jam.get("owner"), dict) else {}
    role = you.get("role") or "guest"
    playing = "playing" if jam.get("playing") else ("paused" if jam.get("queue") else "waiting")
    lines.append(f"Jam {code} · {playing} · you are {you.get('name') or '?'} ({role})")
    if owner:
        lines.append(f"Owner: {owner.get('name') or '?'} ({owner.get('id') or '?'})")
    position = float(jam.get("position") or 0)
    duration = float(jam.get("duration") or 0)
    current = jam.get("track")
    if isinstance(current, dict):
        time_text = fmt_time(position) + (f" / {fmt_time(duration)}" if duration else "")
        lines.append(f"Now playing: {current.get('title') or 'Untitled'} — {current.get('artist') or ''} ({time_text})")
    else:
        lines.append("Now playing: nothing")
    queue = jam.get("queue") or []
    index = jam.get("index", -1)
    lines.append(f"Queue ({len(queue)} songs), revision {jam.get('revision')}:")
    for i, track in enumerate(queue):
        marker = "▶" if i == index else " "
        lines.append(f" {marker} {i + 1:>2}. {track_line(track)}")
    members = jam.get("members") or []
    lines.append(f"Listeners ({len(members)}):")
    for member in members:
        if not isinstance(member, dict):
            continue
        online = "online" if member.get("online") else "offline"
        you_mark = " (you)" if member.get("id") == you.get("id") else ""
        lines.append(f"  - {member.get('name') or '?'}{you_mark} · {member.get('role') or 'guest'} · {online} · {member.get('id') or '?'}")
    return "\n".join(lines)


def format_track(track: Any) -> str:
    return track_line(track) if isinstance(track, dict) else str(track)


def format_search(data: dict[str, Any]) -> str:
    if not isinstance(data, dict):
        return str(data)
    lines = [f"Search: {data.get('query') or ''} ({data.get('filter') or 'all'})"]
    top = data.get("top")
    if isinstance(top, dict) and top:
        lines.append(f"Top: {track_line(top) if top.get('type') in ('track', 'video') else top.get('title') or top.get('name') or ''}")
    for key, label in (("songs", "Songs"), ("albums", "Albums"), ("artists", "Artists"), ("playlists", "Playlists"), ("videos", "Videos")):
        items = data.get(key) or []
        if not items:
            continue
        lines.append(f"{label}:")
        for item in items:
            if isinstance(item, dict):
                if key in ("songs", "videos"):
                    lines.append(f"  {track_line(item)}")
                else:
                    lines.append(f"  {item.get('title') or item.get('name') or 'Untitled'} [{item.get('id') or ''}]")
    return "\n".join(lines)


def format_album(data: dict[str, Any]) -> str:
    lines = [f"Album: {data.get('title') or data.get('name') or 'Untitled'} — {data.get('artist') or ''} [{data.get('id') or ''}]"]
    lines += print_tracks(data.get("tracks") or [])
    return "\n".join(lines)


def format_artist(data: dict[str, Any]) -> str:
    lines = [f"Artist: {data.get('name') or data.get('title') or 'Untitled'} [{data.get('id') or ''}]"]
    if data.get("description"):
        lines.append(str(data["description"]))
    lines.append("Top tracks:")
    lines += print_tracks(data.get("top_tracks") or [])
    for key in ("albums", "singles", "playlists"):
        if data.get(key):
            lines.append(f"{key.title()}:")
            for item in data.get(key):
                if isinstance(item, dict):
                    lines.append(f"  {item.get('title') or item.get('name') or 'Untitled'} [{item.get('id') or ''}]")
    return "\n".join(lines)


def format_playlist(data: dict[str, Any]) -> str:
    item = data.get("playlist") if isinstance(data.get("playlist"), dict) else data
    lines = [f"Playlist: {item.get('title') or item.get('name') or 'Untitled'} [{item.get('id') or ''}]"]
    if item.get("description"):
        lines.append(str(item["description"]))
    lines += print_tracks(item.get("tracks") or [])
    return "\n".join(lines)


def format_library(data: dict[str, Any], title: str = "Library") -> str:
    lines = [title]
    lines.append(f"Liked songs: {len(data.get('liked') or [])}")
    lines += print_tracks(data.get("liked") or [])
    playlists = data.get("playlists") or []
    lines.append(f"Playlists: {len(playlists)}")
    for item in playlists:
        if isinstance(item, dict):
            lines.append(f"  - {item.get('title') or item.get('name') or 'Playlist'} [{item.get('id') or ''}] · {len(item.get('tracks') or [])} songs")
    recent = data.get("recent") or []
    if recent:
        lines.append(f"Recent ({len(recent)}):")
        lines += print_tracks(recent[:10])
    for key, label in (("savedAlbums", "Saved albums"), ("savedArtists", "Followed artists")):
        items = data.get(key) or []
        if items:
            lines.append(f"{label}:")
            for item in items:
                if isinstance(item, dict):
                    lines.append(f"  - {item.get('title') or item.get('name') or 'Untitled'} [{item.get('id') or ''}]")
    searches = data.get("recentSearches") or []
    if searches:
        lines.append("Recent searches: " + ", ".join(str(s) for s in searches))
    return "\n".join(lines)


def format_lyrics(data: dict[str, Any]) -> str:
    lines = data.get("lines") or []
    source = data.get("source") or "No source"
    synced = "synced" if data.get("hasTimestamps") else "plain"
    header = f"Lyrics ({source}, {synced}) [{data.get('videoId') or ''}]"
    body = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "")
        start = line.get("start")
        if start is not None and data.get("hasTimestamps"):
            body.append(f"[{fmt_time(float(start) / 1000)}] {text}")
        else:
            body.append(text)
    return "\n".join([header, *body]) if body else f"{header}\nNo lyrics found."


def format_downloads(data: dict[str, Any]) -> str:
    items = data.get("downloads") if isinstance(data, dict) else data
    items = items or []
    lines = [f"Downloads: {len(items)}"]
    for item in items:
        if isinstance(item, dict):
            size = int(item.get("size") or 0)
            size_text = f" · {size / (1024 * 1024):.1f} MB" if size else ""
            lines.append(f"  {format_track(item)}{size_text}")
    return "\n".join(lines)


def format_state(data: dict[str, Any]) -> str:
    tracks = data.get("tracks") or []
    index = data.get("index", -1)
    lines = [
        f"Player state: {len(tracks)} songs, index {index}, shuffle {'on' if data.get('shuffle') else 'off'}, repeat {data.get('repeat') or 'off'}, volume {data.get('volume', 0)}",
    ]
    source = data.get("source")
    if isinstance(source, dict):
        lines.append(f"Source: {source.get('title') or source.get('type') or '?'}")
    for i, track in enumerate(tracks):
        marker = "▶" if i == index else " "
        lines.append(f" {marker} {i + 1:>2}. {track_line(track)}")
    return "\n".join(lines)


# ── Commands ─────────────────────────────────────────────────────────────────
def cmd_health(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/health", account=False)
    text = f"OK · {data.get('app') or 'Musify'} {data.get('version') or ''} · catalogue: {data.get('catalogue') or '?'}"
    return data, text


def _password_value(value: Any, *, prompt: str, required: bool = True) -> str:
    if value is not None:
        return str(value)
    env = os.environ.get("MUSIFY_PASSWORD")
    if env is not None:
        return env
    if sys.stdin.isatty():
        entered = getpass.getpass(prompt)
        if entered or not required:
            return entered
    if required:
        raise CliError("--password is required (or set MUSIFY_PASSWORD).")
    return ""


def cmd_account_list(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/accounts", account=False)
    lines = [f"Accounts (server default: {data.get('defaultId')}):"]
    for account in data.get("accounts") or []:
        if isinstance(account, dict):
            marker = " (server default)" if account.get("id") == data.get("defaultId") else ""
            lock = "password set" if account.get("hasPassword") else "no password"
            lines.append(f"  - {account.get('name')} [{account.get('id')}] · {lock}{marker}")
    session = ctx.cli_state.get("sessions", {}).get(ctx.url)
    lines.append(f"CLI sign-in for {ctx.url}: {'yes' if session else 'no'}")
    return data, "\n".join(lines)


def cmd_account_create(ctx: Context, args: argparse.Namespace) -> Any:
    body: dict[str, Any] = {"name": args.name}
    if getattr(args, "password", None) is not None:
        body["password"] = args.password
    data = ctx.client.request("POST", "/api/accounts", body=body, account=False)
    account = data.get("account") or {}
    return data, f"Created account {account.get('name')} [{account.get('id')}]"


def cmd_account_login(ctx: Context, args: argparse.Namespace) -> Any:
    password = _password_value(getattr(args, "password", None), prompt="Password: ", required=False)
    data = ctx.client.request("POST", "/api/auth/login", body={"name": args.name, "password": password}, account=False)
    ctx.sync_session()
    account = data.get("account") or {}
    return data, f"Signed in as {account.get('name')} [{account.get('id')}] · session saved for {ctx.url}"


def cmd_account_register(ctx: Context, args: argparse.Namespace) -> Any:
    password = _password_value(getattr(args, "password", None), prompt="New password: ", required=True)
    data = ctx.client.request("POST", "/api/auth/register", body={"name": args.name, "password": password}, account=False)
    ctx.sync_session()
    account = data.get("account") or {}
    return data, f"Created account and signed in as {account.get('name')} [{account.get('id')}]"


def cmd_account_logout(ctx: Context, args: argparse.Namespace) -> Any:
    had_session = bool(ctx.client.session)
    data = ctx.client.request("POST", "/api/auth/logout", account=False)
    ctx.sync_session()
    return data, "Signed out on this CLI." if had_session else "No CLI session was saved."


def cmd_account_whoami(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/auth/session", account=False)
    ctx.sync_session()
    account = data.get("account") if isinstance(data, dict) else None
    if data.get("authenticated") and isinstance(account, dict):
        return data, f"Signed in as {account.get('name')} [{account.get('id')}] on {ctx.url}"
    return data, f"Not signed in on {ctx.url}."


def cmd_account_password(ctx: Context, args: argparse.Namespace) -> Any:
    current = _password_value(getattr(args, "current", None), prompt="Current password: ", required=False)
    new = _password_value(getattr(args, "new_password", None), prompt="New password: ", required=True)
    data = ctx.client.request("POST", "/api/auth/password", body={"currentPassword": current, "newPassword": new}, account=False)
    account = data.get("account") or {}
    return data, f"Password updated for {account.get('name')} [{account.get('id')}]"

def cmd_account_rename(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("PUT", f"/api/accounts/{urlparse.quote(args.account_id, safe='')}", body={"name": args.name}, account=False)
    account = data.get("account") or {}
    return data, f"Renamed profile to {account.get('name')} [{account.get('id')}]"


def cmd_account_delete(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("DELETE", f"/api/accounts/{urlparse.quote(args.account_id, safe='')}", account=False)
    if ctx.cli_state.get("defaultAccount") == args.account_id:
        ctx.cli_state["defaultAccount"] = ""
        ctx.save_state()
    return data, f"Deleted profile {args.account_id}"


def cmd_account_use(ctx: Context, args: argparse.Namespace) -> Any:
    if ctx.client.session:
        session = ctx.client.request("GET", "/api/auth/session", account=False)
        ctx.sync_session()
        account = session.get("account") if isinstance(session, dict) else None
        if session.get("authenticated") and isinstance(account, dict):
            raise CliError(
                f"Signed in as {account.get('name')}. Run `account logout` before `account use`, "
                "or pass `--account NAME` to select another account for one command."
            )
    accounts = ctx.client.request("GET", "/api/accounts", account=False).get("accounts") or []
    wanted = str(args.name).strip()
    chosen = next((a for a in accounts if isinstance(a, dict) and a.get("id") == wanted), None)
    if chosen is None:
        chosen = next((a for a in accounts if isinstance(a, dict) and str(a.get("name") or "").casefold() == wanted.casefold()), None)
    if chosen is None:
        raise CliError(f"Profile '{args.name}' not found.")
    ctx.cli_state["defaultAccount"] = str(chosen.get("id"))
    ctx.save_state()
    return {"account": chosen}, f"Default profile: {chosen.get('name')} [{chosen.get('id')}]"


def cmd_home(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/home")
    lines = ["Home"]
    for shelf in data.get("shelves") or []:
        if isinstance(shelf, dict) and shelf.get("title"):
            lines.append(f"{shelf['title']}: {len(shelf.get('items') or [])} items")
    if data.get("recent"):
        lines.append("Recent:")
        lines += print_tracks(data["recent"][:8])
    lines.append(f"Liked: {data.get('likedCount', 0)} · Playlists: {len(data.get('playlists') or [])}")
    if data.get("upstreamError"):
        lines.append(f"Upstream error: {data['upstreamError']}")
    return data, "\n".join(lines)


def cmd_search(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/search", params={"q": args.query, "filter": args.filter})
    return data, format_search(data)


def cmd_suggest(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/suggestions", params={"q": args.query})
    items = data.get("suggestions") if isinstance(data, dict) else data
    return data, "\n".join(str(item) for item in (items or []))


def cmd_browse(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/browse", params={"params": args.params, "title": args.title or ""})
    lines = [f"Browse: {data.get('title') or args.params}"]
    for key in ("playlists", "albums", "artists"):
        for item in data.get(key) or []:
            if isinstance(item, dict):
                lines.append(f"  {item.get('title') or item.get('name') or 'Untitled'} [{item.get('id') or ''}]")
    return data, "\n".join(lines)


def cmd_album(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", f"/api/album/{urlparse.quote(args.album_id, safe='')}")
    return data, format_album(data)


def cmd_artist(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", f"/api/artist/{urlparse.quote(args.artist_id, safe='')}")
    return data, format_artist(data)


def cmd_playlist_catalogue(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", f"/api/yt/playlist/{urlparse.quote(args.playlist_id, safe='')}")
    return data, format_playlist(data)


def cmd_radio(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", f"/api/radio/{urlparse.quote(args.video_id, safe='')}")
    lines = [f"Radio for {args.video_id}:"]
    lines += print_tracks(data.get("tracks") or [])
    return data, "\n".join(lines)


def cmd_lyrics(ctx: Context, args: argparse.Namespace) -> Any:
    params = {"title": args.title or "", "artist": args.artist or "", "duration": args.duration or ""}
    data = ctx.client.request("GET", f"/api/lyrics/{urlparse.quote(args.video_id, safe='')}", params=params)
    if args.synced and not data.get("hasTimestamps"):
        raise CliError("No synced lyrics were found for this song.")
    return data, format_lyrics(data)


def cmd_library_show(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/library")
    return data, format_library(data)


def cmd_library_search(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/library/search", params={"q": args.query})
    lines = [f"Library search: {args.query}"]
    for key in ("tracks", "playlists", "albums", "artists"):
        items = data.get(key) or []
        if items:
            lines.append(f"{key.title()}:")
            for item in items:
                lines.append(f"  {track_line(item) if key == 'tracks' else (item.get('title') or item.get('name') or '') + ' [' + str(item.get('id') or '') + ']'}")
    return data, "\n".join(lines)


def cmd_library_like(ctx: Context, args: argparse.Namespace) -> Any:
    track = load_track_arg(args.track)
    data = ctx.client.request("POST", "/api/library/like", body={"track": track})
    return data, f"{'Liked' if data.get('liked') else 'Unliked'}: {track_line(track)}"


def cmd_library_save_album(ctx: Context, args: argparse.Namespace) -> Any:
    album = load_json_arg(args.album, "album")
    data = ctx.client.request("POST", "/api/library/albums", body={"album": album})
    return data, f"{'Saved' if data.get('saved') else 'Removed'} album: {album.get('title') or album.get('name') or ''}"


def cmd_library_follow_artist(ctx: Context, args: argparse.Namespace) -> Any:
    artist = load_json_arg(args.artist, "artist")
    data = ctx.client.request("POST", "/api/library/artists", body={"artist": artist})
    return data, f"{'Following' if data.get('saved') else 'Unfollowed'}: {artist.get('name') or artist.get('title') or ''}"


def cmd_library_add_recent(ctx: Context, args: argparse.Namespace) -> Any:
    track = load_track_arg(args.track)
    context = load_json_arg(args.context, "context") if args.context else None
    data = ctx.client.request("POST", "/api/library/recent", body={"track": track, "context": context})
    return data, f"Added to recent: {track_line(track)}"


def cmd_library_clear_searches(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("DELETE", "/api/search/recent")
    return data, "Recent searches cleared."


def cmd_playlist_list(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/library")
    playlists = data.get("playlists") or []
    lines = [f"Playlists: {len(playlists)}"]
    for item in playlists:
        if isinstance(item, dict):
            lines.append(f"  - {item.get('title') or item.get('name') or 'Playlist'} [{item.get('id') or ''}] · {len(item.get('tracks') or [])} songs")
    return {"playlists": playlists}, "\n".join(lines)


def cmd_playlist_create(ctx: Context, args: argparse.Namespace) -> Any:
    body: dict[str, Any] = {"name": args.name, "description": args.description or ""}
    if args.track:
        body["track"] = load_track_arg(args.track)
    data = ctx.client.request("POST", "/api/library/playlists", body=body)
    playlist = data.get("playlist") or {}
    return data, f"Created playlist {playlist.get('title') or playlist.get('name')} [{playlist.get('id')}]"


def cmd_playlist_update(ctx: Context, args: argparse.Namespace) -> Any:
    body: dict[str, Any] = {}
    if args.name is not None:
        body["name"] = args.name
    if args.description is not None:
        body["description"] = args.description
    data = ctx.client.request("PUT", f"/api/library/playlists/{urlparse.quote(args.playlist_id, safe='')}", body=body)
    playlist = data.get("playlist") or {}
    return data, f"Updated playlist {playlist.get('title') or playlist.get('name')} [{playlist.get('id')}]"


def cmd_playlist_delete(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("DELETE", f"/api/library/playlists/{urlparse.quote(args.playlist_id, safe='')}")
    return data, f"Deleted playlist {args.playlist_id}"


def cmd_playlist_add(ctx: Context, args: argparse.Namespace) -> Any:
    track = load_track_arg(args.track)
    body: dict[str, Any] = {"track": track}
    if args.position is not None:
        body["position"] = args.position
    path = f"/api/library/playlists/{urlparse.quote(args.playlist_id, safe='')}/tracks"
    data = ctx.client.request("POST", path, body=body)
    return data, f"Added {track_line(track)} to playlist {args.playlist_id}"


def cmd_playlist_remove(ctx: Context, args: argparse.Namespace) -> Any:
    body: dict[str, Any] = {"video_id": args.video_id}
    if args.index is not None:
        body["index"] = args.index
    path = f"/api/library/playlists/{urlparse.quote(args.playlist_id, safe='')}/remove"
    data = ctx.client.request("POST", path, body=body)
    return data, f"Removed {args.video_id} from playlist {args.playlist_id}"


def cmd_playlist_reorder(ctx: Context, args: argparse.Namespace) -> Any:
    path = f"/api/library/playlists/{urlparse.quote(args.playlist_id, safe='')}/reorder"
    data = ctx.client.request("POST", path, body={"from": args.from_pos, "to": args.to_pos})
    return data, f"Moved song {args.from_pos} to {args.to_pos} in playlist {args.playlist_id}"


def cmd_downloads_list(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/downloads")
    return data, format_downloads(data)


def cmd_downloads_add(ctx: Context, args: argparse.Namespace) -> Any:
    track = load_track_arg(args.track)
    path = f"/api/downloads/{urlparse.quote(str(track['id']), safe='')}"
    data = ctx.client.request("POST", path, body={"track": track}, timeout=300)
    return data, f"Downloaded: {track_line(track)}"


def cmd_downloads_remove(ctx: Context, args: argparse.Namespace) -> Any:
    path = f"/api/downloads/{urlparse.quote(args.video_id, safe='')}"
    data = ctx.client.request("DELETE", path)
    return data, f"Removed download {args.video_id}" if data.get("removed") else f"No download {args.video_id}"


def cmd_state_get(ctx: Context, args: argparse.Namespace) -> Any:
    data = ctx.client.request("GET", "/api/state")
    return data, format_state(data)


def cmd_state_set(ctx: Context, args: argparse.Namespace) -> Any:
    body = load_json_arg(args.body, "player state")
    if not isinstance(body, dict):
        raise CliError("Player state must be a JSON object.")
    data = ctx.client.request("PUT", "/api/state", body=body)
    return data, format_state(data)


# Jams
def cmd_jam_host(ctx: Context, args: argparse.Namespace) -> Any:
    body: dict[str, Any] = {}
    if args.name:
        body["name"] = args.name
    data = ctx.client.request("POST", "/api/jams", body=body)
    ctx.remember_jam(data)
    jam = data.get("jam") or {}
    text = format_jam(jam) + f"\nCode: {data.get('code')} · token saved to {ctx.state_path}"
    return data, text


def cmd_jam_join(ctx: Context, args: argparse.Namespace) -> Any:
    code = "".join(str(args.code).upper().split()).replace("-", "")
    body: dict[str, Any] = {}
    if args.name:
        body["name"] = args.name
    data = ctx.client.request("POST", f"/api/jams/{urlparse.quote(code, safe='')}/join", body=body)
    ctx.remember_jam(data)
    jam = data.get("jam") or {}
    return data, format_jam(jam) + f"\nJoined jam {data.get('code')} · token saved to {ctx.state_path}"


def cmd_jam_state(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    data = ctx.jam_request("GET", f"/api/jams/{urlparse.quote(code, safe='')}", code=code)
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_jam_watch(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    interval = max(0.1, float(args.interval or 1.0))
    last_revision = None
    events = 0
    while True:
        try:
            data = ctx.jam_request("GET", f"/api/jams/{urlparse.quote(code, safe='')}", code=code)
        except CliError as exc:
            if exc.status == 404:
                print("Jam ended.")
                return NO_OUTPUT
            raise
        jam = data.get("jam") if isinstance(data, dict) else data
        if not isinstance(jam, dict):
            raise CliError("The server returned an invalid jam state.")
        revision = jam.get("revision")
        if revision != last_revision:
            last_revision = revision
            events += 1
            if ctx.opts.get("json"):
                print(json.dumps(jam, ensure_ascii=False, separators=(",", ":")), flush=True)
            else:
                print(format_jam(jam), flush=True)
                print("", flush=True)
            if args.max_events and events >= args.max_events:
                return NO_OUTPUT
        time.sleep(interval)


def cmd_jam_add(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    tracks = load_tracks_args(args.tracks)
    if not tracks:
        raise CliError("Provide at least one track.")
    body: dict[str, Any] = {"tracks": tracks}
    if args.index is not None:
        body["index"] = args.index
    data = ctx.jam_request("POST", f"/api/jams/{urlparse.quote(code, safe='')}/queue", code=code, body=body)
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_jam_play_queue(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    tracks = load_tracks_args(args.tracks)
    body = {
        "tracks": tracks,
        "index": args.index if args.index is not None else 0,
        "playing": not args.paused,
        "position": 0,
    }
    data = ctx.jam_request("POST", f"/api/jams/{urlparse.quote(code, safe='')}/queue/replace", code=code, body=body)
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_jam_remove(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    data = ctx.jam_request("POST", f"/api/jams/{urlparse.quote(code, safe='')}/queue/remove", code=code, body={"index": args.index})
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_jam_move(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    data = ctx.jam_request(
        "POST", f"/api/jams/{urlparse.quote(code, safe='')}/queue/move", code=code,
        body={"from": args.from_pos, "to": args.to_pos},
    )
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_jam_control(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    action = args.jam_action
    body: dict[str, Any] = {}
    if action in ("play", "pause") and getattr(args, "position", None) is not None:
        body["position"] = args.position
    if action == "seek":
        body["position"] = args.position
    if action == "jump":
        body["index"] = args.index
        body["playing"] = not getattr(args, "paused", False)
    data = ctx.jam_request("POST", f"/api/jams/{urlparse.quote(code, safe='')}/{action}", code=code, body=body)
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_jam_leave(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    data = ctx.jam_request("POST", f"/api/jams/{urlparse.quote(code, safe='')}/leave", code=code, body={})
    ctx.forget_jam(code)
    message = f"Ended jam {code}." if data.get("ended") else f"Left jam {code}."
    return data, message


def cmd_jam_end(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    data = ctx.jam_request("DELETE", f"/api/jams/{urlparse.quote(code, safe='')}", code=code)
    ctx.forget_jam(code)
    return data, f"Ended jam {code}."


def cmd_jam_kick(ctx: Context, args: argparse.Namespace) -> Any:
    code = ctx.jam_code()
    data = ctx.jam_request(
        "POST", f"/api/jams/{urlparse.quote(code, safe='')}/kick", code=code,
        body={"memberId": args.member},
    )
    jam = data.get("jam") if isinstance(data, dict) else data
    return data, format_jam(jam)


def cmd_api(ctx: Context, args: argparse.Namespace) -> Any:
    method = str(args.method).upper()
    path = args.path
    if not path.startswith("/"):
        path = "/" + path
    body = load_json_arg(args.body, "body") if args.body is not None else None
    token = ctx.opts.get("token") or None
    data = ctx.client.request(method, path, body=body, token=token)
    text = json.dumps(data, ensure_ascii=False, indent=2) if not isinstance(data, str) else data
    return data, text


# ── Parser ───────────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="musify",
        description="Manage and read a running Musify server from the command line.",
        epilog=(
            "Global options work before or after any command: --url, --account, --json, "
            "--code, --token, --state-file. Commands that take TRACK/ALBUM/ARTIST accept "
            "JSON, @file.json, or - for stdin."
        ),
    )
    parser.add_argument("--version", action="version", version=f"musify {__version__}")
    parser.add_argument("--url", help="Musify server URL (default: MUSIFY_URL or http://127.0.0.1:8123)")
    parser.add_argument("--account", help="Profile id or name (default: MUSIFY_ACCOUNT or saved default)")
    parser.add_argument("--json", action="store_true", help="Print JSON output for tools")
    parser.add_argument("--code", help="Jam code for jam commands")
    parser.add_argument("--token", help="Jam member token for jam commands")
    parser.add_argument("--state-file", help="CLI state file (default: ~/.config/musify/cli.json)")

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add(name: str, func: Any, help_text: str, *, needs_account: bool = True) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=help_text)
        command.set_defaults(func=func, needs_account=needs_account)
        return command

    health = add("health", cmd_health, "Check the server", needs_account=False)

    account = add("account", cmd_account_list, "List, sign in to, or manage accounts")
    account_sub = account.add_subparsers(dest="account_command", metavar="SUBCOMMAND")
    for name, func, help_text, needs in (
        ("list", cmd_account_list, "List server accounts", False),
        ("create", cmd_account_create, "Create an account (no sign-in)", False),
        ("register", cmd_account_register, "Create an account and sign in", False),
        ("login", cmd_account_login, "Sign in and save the session on this CLI", False),
        ("logout", cmd_account_logout, "Sign out on this CLI", False),
        ("whoami", cmd_account_whoami, "Show the signed-in account", False),
        ("password", cmd_account_password, "Set or change the signed-in account password", False),
        ("rename", cmd_account_rename, "Rename an account", False),
        ("delete", cmd_account_delete, "Delete an account", False),
        ("use", cmd_account_use, "Set the default account for the CLI", True),
    ):
        p = account_sub.add_parser(name, help=help_text)
        p.set_defaults(func=func, needs_account=needs)
        if name == "create":
            p.add_argument("name")
            p.add_argument("--password", help="Optional password (otherwise the account has no password)")
        elif name in ("login", "register"):
            p.add_argument("name")
            p.add_argument("--password", help="Password (default: prompt, or MUSIFY_PASSWORD)")
        elif name == "password":
            p.add_argument("--current", dest="current", help="Current password (for existing password)")
            p.add_argument("--new-password", dest="new_password", help="New password (default: prompt)")
        elif name == "rename":
            p.add_argument("account_id")
            p.add_argument("name")
        elif name == "delete":
            p.add_argument("account_id")
        elif name == "use":
            p.add_argument("name")

    add("home", cmd_home, "Read the home shelves")

    search = add("search", cmd_search, "Search YouTube Music")
    search.add_argument("query")
    search.add_argument("--filter", default="all", choices=["all", "songs", "albums", "artists", "playlists", "videos"])

    suggest = add("suggest", cmd_suggest, "Get search suggestions")
    suggest.add_argument("query")

    browse = add("browse", cmd_browse, "Read a browse category")
    browse.add_argument("params")
    browse.add_argument("--title", default="")

    album = add("album", cmd_album, "Read an album")
    album.add_argument("album_id")

    artist = add("artist", cmd_artist, "Read an artist")
    artist.add_argument("artist_id")

    playlist_cat = add("playlist-catalogue", cmd_playlist_catalogue, "Read a YouTube Music playlist")
    playlist_cat.add_argument("playlist_id")

    radio = add("radio", cmd_radio, "Build a song radio")
    radio.add_argument("video_id")

    lyrics = add("lyrics", cmd_lyrics, "Read lyrics (synchronized LRC when available)")
    lyrics.add_argument("video_id")
    lyrics.add_argument("--title", default="")
    lyrics.add_argument("--artist", default="")
    lyrics.add_argument("--duration", default="")
    lyrics.add_argument("--synced", action="store_true", help="Fail when only plain lyrics exist")

    library = add("library", cmd_library_show, "Read or change your library")
    library_sub = library.add_subparsers(dest="library_command", metavar="SUBCOMMAND")
    lib_show = library_sub.add_parser("show", help="Read the full library")
    lib_show.set_defaults(func=cmd_library_show, needs_account=True)
    lib_search = library_sub.add_parser("search", help="Search your library")
    lib_search.add_argument("query")
    lib_search.set_defaults(func=cmd_library_search, needs_account=True)
    lib_like = library_sub.add_parser("like", help="Toggle a liked song")
    lib_like.add_argument("track")
    lib_like.set_defaults(func=cmd_library_like, needs_account=True)
    lib_album = library_sub.add_parser("save-album", help="Toggle a saved album")
    lib_album.add_argument("album")
    lib_album.set_defaults(func=cmd_library_save_album, needs_account=True)
    lib_artist = library_sub.add_parser("follow-artist", help="Toggle a followed artist")
    lib_artist.add_argument("artist")
    lib_artist.set_defaults(func=cmd_library_follow_artist, needs_account=True)
    lib_recent = library_sub.add_parser("add-recent", help="Add a recent play")
    lib_recent.add_argument("track")
    lib_recent.add_argument("--context")
    lib_recent.set_defaults(func=cmd_library_add_recent, needs_account=True)
    lib_clear = library_sub.add_parser("clear-searches", help="Clear recent searches")
    lib_clear.set_defaults(func=cmd_library_clear_searches, needs_account=True)

    playlist = add("playlist", cmd_playlist_list, "List or manage local playlists")
    playlist_sub = playlist.add_subparsers(dest="playlist_command", metavar="SUBCOMMAND")
    pl_list = playlist_sub.add_parser("list", help="List playlists")
    pl_list.set_defaults(func=cmd_playlist_list, needs_account=True)
    pl_create = playlist_sub.add_parser("create", help="Create a playlist")
    pl_create.add_argument("name")
    pl_create.add_argument("--description", default="")
    pl_create.add_argument("--track", help="Optional first TRACK JSON/@file/-")
    pl_create.set_defaults(func=cmd_playlist_create, needs_account=True)
    pl_update = playlist_sub.add_parser("update", help="Rename or describe a playlist")
    pl_update.add_argument("playlist_id")
    pl_update.add_argument("--name")
    pl_update.add_argument("--description")
    pl_update.set_defaults(func=cmd_playlist_update, needs_account=True)
    pl_delete = playlist_sub.add_parser("delete", help="Delete a playlist")
    pl_delete.add_argument("playlist_id")
    pl_delete.set_defaults(func=cmd_playlist_delete, needs_account=True)
    pl_add = playlist_sub.add_parser("add", help="Add a song to a playlist")
    pl_add.add_argument("playlist_id")
    pl_add.add_argument("track")
    pl_add.add_argument("--position", type=int)
    pl_add.set_defaults(func=cmd_playlist_add, needs_account=True)
    pl_remove = playlist_sub.add_parser("remove", help="Remove a song from a playlist")
    pl_remove.add_argument("playlist_id")
    pl_remove.add_argument("video_id")
    pl_remove.add_argument("--index", type=int)
    pl_remove.set_defaults(func=cmd_playlist_remove, needs_account=True)
    pl_reorder = playlist_sub.add_parser("reorder", help="Move a song inside a playlist")
    pl_reorder.add_argument("playlist_id")
    pl_reorder.add_argument("from_pos", type=int)
    pl_reorder.add_argument("to_pos", type=int)
    pl_reorder.set_defaults(func=cmd_playlist_reorder, needs_account=True)

    downloads = add("downloads", cmd_downloads_list, "List or manage offline downloads")
    downloads_sub = downloads.add_subparsers(dest="downloads_command", metavar="SUBCOMMAND")
    dl_list = downloads_sub.add_parser("list", help="List downloaded songs")
    dl_list.set_defaults(func=cmd_downloads_list, needs_account=True)
    dl_add = downloads_sub.add_parser("add", help="Download a song for offline use")
    dl_add.add_argument("track")
    dl_add.set_defaults(func=cmd_downloads_add, needs_account=True)
    dl_remove = downloads_sub.add_parser("remove", help="Remove a downloaded song")
    dl_remove.add_argument("video_id")
    dl_remove.set_defaults(func=cmd_downloads_remove, needs_account=True)

    state = add("state", cmd_state_get, "Read or replace the saved player state")
    state_sub = state.add_subparsers(dest="state_command", metavar="SUBCOMMAND")
    st_get = state_sub.add_parser("get", help="Read the saved player state")
    st_get.set_defaults(func=cmd_state_get, needs_account=True)
    st_set = state_sub.add_parser("set", help="Replace the saved player state")
    st_set.add_argument("body", help="Player state JSON/@file/-")
    st_set.set_defaults(func=cmd_state_set, needs_account=True)

    jam = add("jam", cmd_jam_state, "Host, join and control listening jams")
    jam_sub = jam.add_subparsers(dest="jam_command", metavar="SUBCOMMAND")

    def jam_parser(name: str, func: Any, help_text: str) -> argparse.ArgumentParser:
        p = jam_sub.add_parser(name, help=help_text)
        p.set_defaults(func=func, needs_account=True)
        return p

    jh = jam_parser("host", cmd_jam_host, "Start a jam (you become the owner)")
    jh.add_argument("--name", help="Display name in the jam")
    jj = jam_parser("join", cmd_jam_join, "Join a jam with a 6-character code")
    jj.add_argument("code")
    jj.add_argument("--name", help="Display name in the jam")
    jam_parser("state", cmd_jam_state, "Read the current jam state")
    jw = jam_parser("watch", cmd_jam_watch, "Print jam state each time it changes")
    jw.add_argument("--interval", type=float, default=1.0)
    jw.add_argument("--max-events", type=int, default=0)
    ja = jam_parser("add", cmd_jam_add, "Add one or more songs to the shared queue")
    ja.add_argument("tracks", nargs="+", help="Track JSON/@file/- (or a JSON array)")
    ja.add_argument("--index", type=int)
    jp = jam_parser("play-queue", cmd_jam_play_queue, "Owner: replace the queue and start playing")
    jp.add_argument("tracks", nargs="+", help="Track JSON/@file/- (or a JSON array)")
    jp.add_argument("--index", type=int, default=0)
    jp.add_argument("--paused", action="store_true")
    jr = jam_parser("remove", cmd_jam_remove, "Remove a song from the shared queue")
    jr.add_argument("index", type=int)
    jm = jam_parser("move", cmd_jam_move, "Reorder a song in the shared queue")
    jm.add_argument("from_pos", type=int)
    jm.add_argument("to_pos", type=int)
    jpl = jam_parser("play", cmd_jam_control, "Owner: start playback")
    jpl.set_defaults(jam_action="play")
    jpl.add_argument("--position", type=float)
    jpa = jam_parser("pause", cmd_jam_control, "Owner: pause playback")
    jpa.set_defaults(jam_action="pause")
    jpa.add_argument("--position", type=float)
    jn = jam_parser("next", cmd_jam_control, "Owner: go to the next song")
    jn.set_defaults(jam_action="next")
    jpr = jam_parser("prev", cmd_jam_control, "Owner: go to the previous song or restart")
    jpr.set_defaults(jam_action="prev")
    js = jam_parser("seek", cmd_jam_control, "Owner: seek to a position in seconds")
    js.set_defaults(jam_action="seek")
    js.add_argument("position", type=float)
    jju = jam_parser("jump", cmd_jam_control, "Owner: jump to a queue index")
    jju.set_defaults(jam_action="jump")
    jju.add_argument("index", type=int)
    jju.add_argument("--paused", action="store_true")
    jk = jam_parser("kick", cmd_jam_kick, "Owner: remove a listener from the jam")
    jk.add_argument("member", help="Listener ID from jam state")
    jam_parser("leave", cmd_jam_leave, "Leave the jam (the owner leaving ends it)")
    jam_parser("end", cmd_jam_end, "Owner: end the jam for everyone")

    api = add("api", cmd_api, "Send any API request (for tools)")
    api.add_argument("method", help="HTTP method, e.g. GET or POST")
    api.add_argument("path", help="API path starting with /api/")
    api.add_argument("--body", help="JSON body, @file, or - for stdin")

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        opts, rest = extract_globals(raw_argv)
    except CliError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 2
    parser = build_parser()
    try:
        args = parser.parse_args(rest)
    except SystemExit as exc:
        return int(exc.code or 0)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    opts.setdefault("json", False)
    ctx = Context(opts)
    try:
        if getattr(args, "needs_account", True):
            ctx.resolve_account()
        elif opts.get("account"):
            # Account-only endpoints do not need resolution; pass the id through.
            ctx.client.account = str(opts["account"])
        result = args.func(ctx, args)
        ctx.sync_session()
        if result is NO_OUTPUT:
            return 0
        data, text = result
        if opts.get("json"):
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            if text:
                print(text)
        return 0
    except CliError as exc:
        if opts.get("json"):
            print(json.dumps({"error": exc.message, "status": exc.status}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"error: {exc.message}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        print("", file=sys.stderr)
        return 130
    except Exception as exc:  # never show a raw traceback to a tool by default
        if os.environ.get("MUSIFY_CLI_DEBUG"):
            raise
        if opts.get("json"):
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
