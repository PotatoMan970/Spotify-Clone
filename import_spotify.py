#!/usr/bin/env python3
"""Import a Spotify playlist ZIP export into a Musify account.

Usage:
    python3 import_spotify.py /path/to/spotify_playlists.zip
    python3 import_spotify.py            # uses ./spotify_playlists.zip

The script extracts the ZIP to a temporary folder, searches each song with
yt-dlp the same way the Musify server does, writes the playlists to the
account's state.json, and removes the temporary files when it exits.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_ZIP = ROOT / "spotify_playlists.zip"
DATA_DIR = ROOT / "data"
SEARCH_LIMIT = 20

NOISE_WORDS = [
    "official", "audio", "video", "lyric", "visualizer", "visualiser",
    "m/v", "mv", "hd", "hq", "4k", "remaster", "explicit", "clean version",
    "color coded",
]
NOISE_PHRASES = [
    "official music video", "official lyric video", "official audio",
    "official video", "music video", "lyric video", "visualizer",
    "visualiser", "official", "audio", "video", "lyrics", "m/v", "mv",
]
NOISE_TAG_RE = re.compile(
    r"\s*[\(\[\{]\s*(official\s+(audio|video|music\s+video|lyric\s+video)|audio|lyrics?|hq|hd|visualizer|visualiser)\s*[\)\]\}]\s*",
    re.I,
)
BAD_VERSION_RE = re.compile(
    r"\b(cover|karaoke|tribute|parody|8\s*bit|nightcore|instrumental)\b", re.I
)


def find_ytdlp() -> str:
    custom = os.environ.get("MUSIFY_YTDLP", "").strip()
    if custom:
        return custom
    for candidate in (ROOT / ".venv" / "bin" / "yt-dlp", ROOT / "yt-dlp"):
        if candidate.is_file():
            return str(candidate)
    return "yt-dlp"


def normalize_artist_name(raw: str) -> str:
    name = str(raw or "").strip()
    for _ in range(4):
        lower = name.lower()
        changed = False
        for suffix in (" - topic", "vevo", " official", " music"):
            if lower.endswith(suffix) and len(name) > len(suffix):
                name = name[: -len(suffix)].strip()
                changed = True
                break
        if not changed:
            break
    return name


def strip_noise_segments(value: str) -> str:
    chars = list(value)
    out = []
    i = 0
    pairs = {"(": ")", "[": "]", "{": "}", "【": "】"}
    while i < len(chars):
        ch = chars[i]
        close = pairs.get(ch)
        if close and close in chars[i + 1:]:
            end = i + 1 + chars[i + 1:].index(close)
            inner = "".join(chars[i + 1:end]).lower()
            is_noise = any(word in inner for word in NOISE_WORDS) and "feat" not in inner and "ft." not in inner
            if is_noise:
                i = end + 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def strip_noise_suffix(value: str) -> str:
    lower = value.lower()
    for phrase in NOISE_PHRASES:
        for sep in (" - ", " – ", " — ", " | ", ": "):
            needle = sep + phrase
            if lower.endswith(needle) and len(value) > len(needle):
                return value[: -len(needle)].strip()
    return value


def strip_artist_name(value: str, artist: str) -> str:
    trimmed = value.strip()
    candidate = str(artist or "").strip()
    if not candidate:
        return trimmed
    cand_lower = candidate.lower()
    lower = trimmed.lower()
    if lower.startswith(cand_lower) and len(trimmed) > len(candidate):
        rest = trimmed[len(candidate):].lstrip()
        for sep in ("-", "–", "—", ":", "|", "•", "/"):
            if rest.startswith(sep):
                after = rest[len(sep):].strip()
                if after:
                    return after
    if lower.endswith(cand_lower) and len(trimmed) > len(candidate):
        before = trimmed[: len(trimmed) - len(candidate)].rstrip()
        for sep in ("-", "–", "—", ":", "|", "•", "/"):
            if before.endswith(sep):
                body = before[: -len(sep)].strip()
                if body:
                    return body
    return trimmed


def clean_track_title(raw_title: str, artists: list[str]) -> str:
    original = str(raw_title or "").strip()
    if not original:
        return ""
    title = strip_noise_suffix(strip_noise_segments(original).strip())
    for artist in artists:
        for variant in (normalize_artist_name(artist), str(artist).strip()):
            stripped = strip_artist_name(title, variant)
            if stripped != title.strip():
                title = stripped
                break
    title = " ".join(title.split())
    title = title.strip(" -–—:|•/\t\r\n")
    return title or original


def norm(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[\u2018\u2019'`´\.]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def norm_title(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[\u2018\u2019'`´\.]", "", text)
    text = re.sub(r"\s*[\(\[\{]\s*(feat\.?|ft\.?|featuring|with)\b[^\)\]\}]*[\)\]\}]\s*", " ", text)
    text = re.sub(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", " ", text)
    text = NOISE_TAG_RE.sub(" ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def split_artists(value: str) -> list[str]:
    return [part.strip() for part in str(value or "").split(";") if part.strip()]


def read_playlists(csv_paths: list[Path]) -> list[tuple[str, list[dict]]]:
    """Read CSV files in ZIP order and keep their track row order."""
    playlists = []
    for path in csv_paths:
        rows = []
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for row in csv.DictReader(io.StringIO(text)):
            title = (row.get("Track Name") or "").strip()
            artists = split_artists(row.get("Artist Name(s)") or "")
            if not title or not artists:
                continue
            rows.append({
                "title": title,
                "artists": artists,
                "album": (row.get("Album Name") or "").strip(),
                "duration_ms": row.get("Duration (ms)") or "",
                "key": norm_title(title) + "|" + norm(" ".join(artists)),
            })
        playlists.append((path.name, rows))
    return playlists


def playlist_name(csv_name: str) -> str:
    name = csv_name[:-4] if csv_name.lower().endswith(".csv") else csv_name
    name = name.replace("_", " ").strip()
    return name or csv_name


def search_query(item: dict) -> str:
    return " ".join(f"{item['title']} {' '.join(item['artists'])}".split())


def map_entry(entry: dict) -> dict | None:
    """Match the track shape used by the Musify server's track_from_ytdlp."""
    video_id = str(entry.get("id") or "").strip()
    if not video_id or video_id == "NA":
        return None
    raw_title = str(entry.get("title") or "Untitled").strip() or "Untitled"
    channel = str(entry.get("channel") or entry.get("uploader") or entry.get("artist") or "").strip()
    channel_id = str(entry.get("channel_id") or "").strip()
    artists = []
    if channel:
        artist_entry = {"name": channel}
        if channel_id:
            artist_entry["id"] = channel_id
        artists.append(artist_entry)
    if not artists:
        artists = [{"name": "Unknown artist"}]
    artist_names = [a["name"] for a in artists]
    title = clean_track_title(raw_title, artist_names)
    thumb = ""
    for item in entry.get("thumbnails") or []:
        if isinstance(item, dict) and item.get("url"):
            thumb = str(item["url"])
    if not thumb:
        thumb = str(entry.get("thumbnail") or "")
    if not thumb:
        thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    try:
        duration = max(0, int(float(entry.get("duration") or 0)))
    except (TypeError, ValueError):
        duration = 0
    artist_line = ", ".join(artist_names)
    return {
        "type": "track",
        "id": video_id,
        "videoId": video_id,
        "title": title[:300],
        "artists": artists,
        "artist": artist_line,
        "album": None,
        "duration": duration,
        "thumbnail": thumb[:1000],
        "thumbnailUrl": thumb[:1000],
        "isExplicit": bool(entry.get("isExplicit", False)),
    }


def score_track(item: dict, track: dict, raw_entry: dict) -> float:
    source_title = norm_title(clean_track_title(item["title"], item["artists"]))
    candidate_title = norm_title(track["title"])
    if not source_title or not candidate_title:
        return -999
    raw_candidate_title = norm_title(str(raw_entry.get("title") or ""))
    if BAD_VERSION_RE.search(candidate_title) and not BAD_VERSION_RE.search(source_title):
        return -999
    if BAD_VERSION_RE.search(raw_candidate_title) and not BAD_VERSION_RE.search(source_title):
        return -999

    st_compact = source_title.replace(" ", "")
    ct_compact = candidate_title.replace(" ", "")
    if source_title == candidate_title or (len(st_compact) >= 3 and st_compact == ct_compact):
        title_score = 100.0
    elif candidate_title.startswith(source_title + " ") or source_title.startswith(candidate_title + " "):
        title_score = 58.0
    elif f" {source_title} " in f" {raw_candidate_title} " or f" {candidate_title} " in f" {source_title} ":
        title_score = 38.0
    elif f" {source_title} " in f" {candidate_title} ":
        title_score = 38.0
    else:
        src_tokens = set(source_title.split())
        cand_tokens = set(candidate_title.split())
        common = len(src_tokens & cand_tokens)
        if common and common / max(1, len(src_tokens)) >= 0.8:
            title_score = 28.0
        else:
            return -999

    source_artists = {norm(a) for a in item["artists"] if norm(a)}
    channel = normalize_artist_name(track["artists"][0]["name"]) if track.get("artists") else ""
    channel_norm = norm(channel)
    matched = set()
    for src in source_artists:
        if not src or not channel_norm:
            continue
        if src == channel_norm or src in channel_norm or channel_norm in src:
            matched.add(src)
    artist_in_title = any(
        src and (f" {src} " in f" {raw_candidate_title} " or src in channel_norm)
        for src in source_artists
    )
    if matched:
        artist_score = 65.0 if len(matched) >= len(source_artists) else 45.0
    elif artist_in_title:
        artist_score = 45.0
    else:
        artist_score = -60.0

    try:
        src_duration = int(float(item.get("duration_ms") or 0)) / 1000.0
    except ValueError:
        src_duration = 0.0
    cand_duration = float(track.get("duration") or 0)
    duration_score = 0.0
    if src_duration > 0 and cand_duration > 0:
        diff = abs(src_duration - cand_duration)
        if diff <= 3:
            duration_score = 25.0
        elif diff <= 8:
            duration_score = 15.0
        elif diff <= 15:
            duration_score = 5.0
        elif diff <= 35:
            duration_score = -10.0
        else:
            return -999

    total = title_score + artist_score + duration_score
    if artist_score == -60:
        return -999
    return total


def search_item(ytdlp: str, item: dict) -> tuple[dict | None, str]:
    query = search_query(item)
    args = [
        ytdlp, "--flat-playlist", "--dump-single-json", "--no-warnings",
        "--socket-timeout", "10", "--playlist-end", str(SEARCH_LIMIT),
        f"ytsearch{SEARCH_LIMIT}:{query}",
    ]
    data = None
    last_error = "search failed"
    for attempt in range(2):
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=35)
        except (OSError, subprocess.TimeoutExpired) as exc:
            last_error = f"search failed: {exc}"
            time.sleep(1)
            continue
        if result.returncode != 0:
            last_error = "search failed"
            time.sleep(1)
            continue
        try:
            data = json.loads(result.stdout)
            break
        except ValueError:
            last_error = "search failed"
            time.sleep(1)
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return None, last_error if data is None else "no results"
    best = None
    best_score = -999.0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        track = map_entry(entry)
        if not track:
            continue
        score = score_track(item, track, entry)
        if score > best_score:
            best, best_score = track, score
    if best is not None and best_score >= 100:
        return best, ""
    return None, "no good match"


def load_target_account(account_name: str) -> tuple[str, Path]:
    accounts_path = DATA_DIR / "accounts" / "accounts.json"
    try:
        payload = json.loads(accounts_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Could not read {accounts_path}: {exc}")
    accounts = payload.get("accounts") if isinstance(payload, dict) else None
    if not isinstance(accounts, list):
        raise SystemExit("No accounts found.")
    wanted = account_name.strip().casefold()
    for account in accounts:
        if not isinstance(account, dict):
            continue
        if str(account.get("name") or "").strip().casefold() == wanted or str(account.get("id") or "") == account_name:
            account_id = str(account.get("id") or "")
            return account_id, DATA_DIR / "accounts" / account_id / "state.json"
    names = ", ".join(str(a.get("name") or "?") for a in accounts if isinstance(a, dict))
    raise SystemExit(f"Account '{account_name}' not found. Accounts: {names}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Import Spotify playlist CSVs into a Musify account.")
    parser.add_argument("zip_path", nargs="?", default=str(DEFAULT_ZIP), help="Spotify export ZIP file")
    parser.add_argument("--account", default="Jacob", help="Musify username that gets the playlists (default: Jacob)")
    parser.add_argument("--workers", type=int, default=8, help="Parallel search workers")
    args = parser.parse_args()

    zip_path = Path(args.zip_path).expanduser().resolve()
    if not zip_path.is_file():
        raise SystemExit(f"ZIP file not found: {zip_path}")
    ytdlp = find_ytdlp()

    account_id, state_path = load_target_account(args.account)
    print(f"Importing {zip_path.name} into account {args.account} ({account_id})")
    print(f"Using yt-dlp: {ytdlp}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="musify-spotify-"))
    try:
        with zipfile.ZipFile(zip_path) as archive:
            csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            archive.extractall(tmp_dir)
        # Keep ZIP order for playlists and file order for rows.
        csv_paths = []
        for name in csv_names:
            candidate = tmp_dir / name
            if candidate.is_file() and "__MACOSX" not in Path(name).parts and not Path(name).name.startswith("._"):
                csv_paths.append(candidate)
        playlists = read_playlists(csv_paths)

        unique = {}
        for _csv_name, rows in playlists:
            for row in rows:
                unique.setdefault(row["key"], row)
        print(f"Found {len(playlists)} CSV playlists, {sum(len(r) for _, r in playlists)} rows, {len(unique)} unique songs")

        def worker(item: dict) -> tuple[str, dict | None, str]:
            return item["key"], *search_item(ytdlp, item)

        matches = {}
        failed = []
        done = 0
        started = time.time()
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = [pool.submit(worker, item) for item in unique.values()]
            for future in as_completed(futures):
                key, track, error = future.result()
                done += 1
                if track:
                    matches[key] = track
                else:
                    failed.append((key, error))
                if done % 50 == 0 or done == len(futures):
                    print(f"Searched {done}/{len(futures)} (matched {len(matches)}, {time.time() - started:.0f}s)", flush=True)

        state = json.loads(state_path.read_text(encoding="utf-8"))
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        existing_playlists = [p for p in state.get("playlists", []) if isinstance(p, dict)]
        imported_names = set()
        new_playlists = []
        stats = {"playlists": 0, "tracks": 0, "skipped": 0}

        for csv_name, rows in playlists:
            title = playlist_name(csv_name)
            imported_names.add(title.casefold())
            tracks = []
            seen_ids = set()
            for row in rows:
                track = matches.get(row["key"])
                if not track:
                    stats["skipped"] += 1
                    continue
                if track["id"] in seen_ids:
                    continue
                seen_ids.add(track["id"])
                copied = dict(track)
                copied["addedAt"] = stamp
                tracks.append(copied)
            thumb = tracks[0]["thumbnail"] if tracks else ""
            new_playlists.append({
                "type": "playlist",
                "id": "local-" + secrets.token_hex(6),
                "title": title[:120],
                "name": title[:120],
                "description": f"Imported from {csv_name}",
                "author": "You",
                "thumbnail": thumb,
                "thumbnailUrl": thumb,
                "trackCount": len(tracks),
                "tracks": tracks,
                "createdAt": stamp,
                "updatedAt": stamp,
                "local": True,
            })
            stats["playlists"] += 1
            stats["tracks"] += len(tracks)

            if csv_name.casefold() == "liked_songs.csv":
                liked = [t for t in state.get("liked", []) if isinstance(t, dict)]
                liked_ids = {str(t.get("id") or t.get("videoId") or "") for t in liked}
                for track in tracks:
                    if track["id"] not in liked_ids:
                        liked.append(track)
                        liked_ids.add(track["id"])
                state["liked"] = liked

        # Replace same-name playlists, keep all other existing playlists after imports.
        remaining = [p for p in existing_playlists if str(p.get("title") or p.get("name") or "").casefold() not in imported_names]
        state["playlists"] = new_playlists + remaining
        tmp_state = state_path.with_suffix(".import.tmp")
        tmp_state.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp_state, state_path)

        print(f"Done: {stats['playlists']} playlists, {stats['tracks']} tracks, {stats['skipped']} skipped")
        if failed:
            print(f"Unmatched unique songs: {len(failed)}")
        print("Temporary extracted files removed.")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
