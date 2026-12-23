"""Synchronized lyrics: LRC parsing, strict matching and LRCLIB fallback.

The rules follow Rustify's lyric chain:

* Parse LRC text with repeated stamps, optional fractions and enhanced-LRC
  word stamps. Tag lines without a time are skipped.
* Try YouTube Music first. A plain result does not stop the search, because
  another provider may still have a timed copy.
* Try LRCLIB with a strict match: exact title (version tags ignored), artist
  match and a 15-second duration tolerance. Never show another song's words.
* Instrumentals have no lyrics. Timings that run far past the song's end
  belong to another recording and are shown as plain text instead.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import quote_plus

from . import __version__, search

STAMP_RE = re.compile(r"^\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
WORD_STAMP_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
BRACKET_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")

DURATION_TOLERANCE = 15  # seconds
LATE_LINE_MS = 5_000
LRCLIB_GET = "https://lrclib.net/api/get"
LRCLIB_SEARCH = "https://lrclib.net/api/search"

TITLE_NOISE = re.compile(r"(official|audio|video|lyric|visuali[sz]er|m/v|\bmv\b|\bhd\b|\bhq\b|4k|remaster|explicit|color coded|clean version)", re.I)
BRACKET_SEGMENT = re.compile(r"\s*[\(\[\{【]([^\)\]\}】]*)[\)\]\}】]")
ARTIST_SEPARATORS = "-–—:|•/"

VERSION_WORDS = frozenset({
    "remaster", "remastered", "version", "edit", "mix", "remix", "radio",
    "extended", "album", "track", "live", "mono", "stereo", "acoustic",
    "demo", "deluxe", "bonus", "explicit", "clean", "single", "instrumental",
    "original", "from",
})


# ── LRC parsing ─────────────────────────────────────────────────────────────
def parse_lrc(text: Any) -> list[dict[str, Any]]:
    """Parse LRC text into sorted ``{text, start, end}`` lines (milliseconds)."""
    if not isinstance(text, str):
        return []
    found: list[dict[str, Any]] = []
    for raw in text.splitlines():
        rest = raw.strip()
        times: list[int] = []
        while True:
            match = STAMP_RE.match(rest)
            if not match:
                break
            minutes, seconds, fraction = match.groups()
            millis = int(fraction.ljust(3, "0")) if fraction else 0
            times.append(int(minutes) * 60_000 + int(seconds) * 1_000 + millis)
            rest = rest[match.end():]
        if not times:
            continue
        cleaned = " ".join(WORD_STAMP_RE.sub("", rest).split())
        for start in times:
            found.append({"text": cleaned, "start": start, "end": None})
    found.sort(key=lambda line: line["start"])
    for index, line in enumerate(found):
        next_start = None
        for later in found[index + 1:]:
            if later["start"] > line["start"]:
                next_start = later["start"]
                break
        line["end"] = next_start
    return found


def plain_lines(text: Any) -> list[dict[str, Any]]:
    if not isinstance(text, str):
        return []
    lines = [line.strip() for line in text.splitlines()]
    # Keep the shape predictable: no leading/trailing empty lines.
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return [{"text": line, "start": None, "end": None} for line in lines if line]


# ── Strict song matching ────────────────────────────────────────────────────
def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def strip_version(title: str) -> str | None:
    """Return the title without a trailing version tag, or None."""
    title = _one_line(title)
    positions = [pos for sep in (" - ", " – ", "(", "[") if (pos := title.find(sep)) >= 0]
    if not positions:
        return None
    at = min(positions)
    head = title[:at].strip()
    if not head:
        return None
    tail_fold = search.fold(title[at:])
    words = [word for word in tail_fold.split(" ") if word]
    is_tag = (
        bool(words) and all(
            word in VERSION_WORDS or word.isdigit() or word in ("feat", "ft")
            for word in words
        )
    ) or "feat " in tail_fold or tail_fold.startswith("ft ")
    return head if is_tag else None


def _keys(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        key = search.fold(value)
        if key and key not in out:
            out.append(key)
    return out


def title_keys(title: str) -> list[str]:
    raw = [_one_line(title)]
    base = strip_version(title)
    if base:
        raw.append(base)
    return _keys(raw)


def artist_keys(artists: Any) -> list[str]:
    if isinstance(artists, str):
        values = [artists]
    elif isinstance(artists, (list, tuple)):
        values = [str(item) for item in artists if item]
    else:
        values = []
    return _keys([_one_line(value) for value in values])


def accepts(
    wanted_title: Any,
    wanted_artists: Any,
    wanted_duration: Any,
    found_title: Any,
    found_artists: Any,
    found_duration: Any,
) -> bool:
    """True when a lyrics site's answer describes the same song."""
    wanted_titles = title_keys(_one_line(wanted_title))
    found_titles = title_keys(_one_line(found_title))
    if not wanted_titles or not found_titles:
        return False
    if not any(title in found_titles for title in wanted_titles):
        return False

    wanted_keys = artist_keys(wanted_artists)
    found_keys = artist_keys(found_artists)
    if not wanted_keys or not found_keys:
        return False
    same_artist = any(
        a == b or a in b or b in a
        for a in wanted_keys
        for b in found_keys
    )
    if not same_artist:
        return False

    try:
        wanted_sec = int(float(wanted_duration or 0))
        found_sec = int(float(found_duration or 0))
    except (TypeError, ValueError):
        wanted_sec, found_sec = 0, 0
    if wanted_sec > 0 and found_sec > 0:
        return abs(wanted_sec - found_sec) <= DURATION_TOLERANCE
    return True


def synced_for(lines: list[dict[str, Any]], duration_sec: int) -> bool:
    """Whether timings fit the song instead of a longer recording."""
    timed = [line for line in lines if line.get("start") is not None]
    if not timed:
        return False
    try:
        duration = int(duration_sec or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration <= 0:
        return True
    last = max(int(line["start"]) for line in timed)
    return last <= duration * 1000 + LATE_LINE_MS


# ── Provider helpers ────────────────────────────────────────────────────────
def _normalize_artist_name(raw: str) -> str:
    name = _one_line(raw)
    for _ in range(4):
        lower = name.casefold()
        for suffix in (" - topic", "vevo", " official", " music"):
            if lower.endswith(suffix) and len(name) > len(suffix):
                name = name[: len(name) - len(suffix)].strip()
                break
        else:
            break
    return name


def clean_title(raw_title: str, artist: Any = None) -> str:
    """Remove noise tags and the artist name from a song title."""
    original = _one_line(raw_title)
    if not original:
        return original
    title = BRACKET_SEGMENT.sub(
        lambda match: "" if TITLE_NOISE.search(match.group(1) or "")
        and "feat" not in (match.group(1) or "").casefold()
        and "ft." not in (match.group(1) or "").casefold() else match.group(0),
        original,
    )
    title = re.sub(
        r"\s*[-–—:|]\s*(?:official\s+)?(?:music\s+video|lyric\s+video|video|audio|lyrics|visuali[sz]er|m/v|mv|official)\s*$",
        "",
        title,
        flags=re.I,
    )
    candidates: list[str] = []
    if isinstance(artist, str):
        values = [artist]
    elif isinstance(artist, (list, tuple)):
        values = [str(item) for item in artist if item]
    else:
        values = []
    for value in values:
        for part in value.split(","):
            name = _one_line(part)
            if name and name.casefold() != "unknown artist":
                candidates.append(name)
    for raw_name in candidates:
        for candidate in dict.fromkeys((_normalize_artist_name(raw_name), raw_name.strip())):
            if not candidate:
                continue
            escaped = re.escape(candidate)
            title = re.sub(
                rf"\s*[\(\[\{{]\s*{escaped}\s*[\)\]\}}]",
                "",
                title,
                flags=re.I,
            )
            prefix = re.compile(rf"^\s*{escaped}\s*[-–—:|•/]\s*", re.I)
            suffix = re.compile(rf"\s*[-–—:|•/]\s*{escaped}\s*$", re.I)
            if prefix.search(title):
                title = prefix.sub("", title, count=1)
                break
            if suffix.search(title):
                title = suffix.sub("", title, count=1)
                break
    title = _one_line(title).strip(f" {ARTIST_SEPARATORS}")
    return title or original


def _clean_title(title: str) -> str:
    cleaned = clean_title(title)
    cleaned = _one_line(BRACKET_RE.sub(" ", cleaned))
    return cleaned or _one_line(title)


def _first_artist(artist: str) -> str:
    first = _one_line(str(artist or "").split(",")[0])
    return first or _one_line(artist)


def _split_artists(artist: Any, artists: Any = None) -> list[str]:
    if isinstance(artists, (list, tuple)) and artists:
        values = [str(item) for item in artists if item]
        if values:
            return values
    if isinstance(artists, str) and artists.strip():
        artist = artists
    text = _one_line(artist)
    if not text:
        return []
    parts = [part.strip() for part in re.split(r"[,;&]", text) if part.strip()]
    return parts or [text]


def _normalize_lines(raw_lines: Any, *, has_timestamps: bool) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    if not isinstance(raw_lines, list):
        return lines
    for raw in raw_lines:
        if isinstance(raw, dict):
            text = str(raw.get("text") or "")
            start = raw.get("start")
            end = raw.get("end")
            if start is None and "start_time" in raw:
                start = raw.get("start_time")
            if end is None and "end_time" in raw:
                end = raw.get("end_time")
        elif isinstance(raw, str):
            text, start, end = raw, None, None
        else:
            text = str(getattr(raw, "text", "") or "")
            start = getattr(raw, "start_time", None)
            end = getattr(raw, "end_time", None)
        if not has_timestamps or start is None:
            lines.append({"text": text, "start": None, "end": None})
            continue
        try:
            start_ms = int(float(start))
        except (TypeError, ValueError):
            lines.append({"text": text, "start": None, "end": None})
            continue
        try:
            end_ms = int(float(end)) if end is not None else None
        except (TypeError, ValueError):
            end_ms = None
        if end_ms is not None and end_ms <= start_ms:
            end_ms = None
        lines.append({"text": text, "start": start_ms, "end": end_ms})
    # Fill missing end times from the next line's start.
    timed = [line for line in lines if line.get("start") is not None]
    timed.sort(key=lambda line: line["start"])
    for index, line in enumerate(timed):
        if line.get("end") is None:
            line["end"] = timed[index + 1]["start"] if index + 1 < len(timed) else None
    return lines


def _as_plain(result: dict[str, Any]) -> dict[str, Any]:
    plain_text = result.get("plain")
    if not isinstance(plain_text, str) or not plain_text.strip():
        plain_text = "\n".join(str(line.get("text") or "") for line in result.get("lines") or [])
    return {
        "lines": plain_lines(plain_text),
        "plain": plain_text,
        "source": result.get("source"),
        "provider": result.get("provider"),
        "hasTimestamps": False,
    }


def _no_lyrics(video_id: str = "") -> dict[str, Any]:
    return {
        "videoId": video_id,
        "lines": [],
        "plain": "",
        "source": None,
        "provider": None,
        "hasTimestamps": False,
    }


def _default_fetch(url: str, timeout: float = 6.0) -> str | None:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"Musify/{__version__}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(2_000_000).decode("utf-8", errors="replace")
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError, ValueError):
        return None


class LyricsService:
    """Lyrics chain: YouTube Music first, then LRCLIB for missing/synced words."""

    def __init__(
        self,
        yt: Any = None,
        *,
        fetch: Callable[[str], str | bytes | None] | None = None,
        cache_seconds: float = 3600.0,
        max_cache: int = 250,
    ):
        self.yt = yt
        self._fetch = fetch or _default_fetch
        self._cache_seconds = cache_seconds
        self._max_cache = max_cache
        self._lock = threading.RLock()
        self._cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}

    # ── Cache ────────────────────────────────────────────────────────────────
    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def _cache_get(self, key: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] > time.monotonic():
                return copy.deepcopy(hit[1])
            if hit:
                self._cache.pop(key, None)
        return None

    def _cache_put(self, key: tuple[Any, ...], value: dict[str, Any]) -> None:
        with self._lock:
            self._cache[key] = (time.monotonic() + self._cache_seconds, copy.deepcopy(value))
            while len(self._cache) > self._max_cache:
                oldest = next(iter(self._cache))
                self._cache.pop(oldest, None)

    # ── Public API ───────────────────────────────────────────────────────────
    def get(
        self,
        video_id: str,
        *,
        title: str = "",
        artist: str = "",
        artists: Any = None,
        duration: Any = 0,
        title_aliases: Any = None,
    ) -> dict[str, Any]:
        try:
            duration_sec = max(0, int(float(duration or 0)))
        except (TypeError, ValueError):
            duration_sec = 0

        raw_title = _one_line(title)
        meta_title = raw_title
        meta_artists = _split_artists(artist, artists)
        if (not meta_title or not meta_artists) and self.yt is not None:
            brief = None
            getter = getattr(self.yt, "track_brief", None)
            if callable(getter):
                try:
                    brief = getter(video_id)
                except Exception:
                    brief = None
            if isinstance(brief, dict):
                meta_title = meta_title or _one_line(brief.get("title"))
                raw_title = raw_title or meta_title
                if not meta_artists:
                    meta_artists = _split_artists(
                        brief.get("artist") or "",
                        brief.get("artists"),
                    )
                if not duration_sec:
                    try:
                        duration_sec = max(0, int(float(brief.get("duration") or 0)))
                    except (TypeError, ValueError):
                        duration_sec = 0

        raw_title = raw_title or meta_title
        if meta_title:
            meta_title = clean_title(meta_title, meta_artists)
        aliases = _split_artists(title_aliases) if title_aliases else []
        aliases = [clean_title(alias, meta_artists) for alias in aliases if _one_line(alias)]
        candidates = [meta_title, *aliases] if meta_title else aliases
        # If the cleaned title finds no lyrics, try the original title and a
        # title with the artist name put back in front of the song name.
        fallbacks: list[str] = []
        if raw_title and raw_title.casefold() != meta_title.casefold():
            fallbacks.append(raw_title)
        if meta_title and meta_artists:
            fallbacks.append(f"{meta_artists[0]} - {meta_title}")
        seen_titles: set[str] = set()
        titles_to_try: list[str] = []
        for candidate in [*candidates, *fallbacks]:
            candidate = _one_line(candidate)
            key = candidate.casefold()
            if candidate and key not in seen_titles:
                seen_titles.add(key)
                titles_to_try.append(candidate)

        cache_key = (
            video_id,
            "|".join(titles_to_try),
            "|".join(a.casefold() for a in meta_artists),
            duration_sec,
        )
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        result = self._resolve(
            video_id,
            titles_to_try=titles_to_try,
            artists=meta_artists,
            duration_sec=duration_sec,
        )
        self._cache_put(cache_key, result)
        return copy.deepcopy(result)

    # ── Chain ────────────────────────────────────────────────────────────────
    def _resolve(
        self,
        video_id: str,
        *,
        titles_to_try: list[str],
        artists: list[str],
        duration_sec: int,
    ) -> dict[str, Any]:
        first_plain: dict[str, Any] | None = None

        yt_result = self._youtube(video_id)
        if yt_result and yt_result["lines"]:
            if yt_result.get("hasTimestamps") and synced_for(yt_result["lines"], duration_sec):
                yt_result["videoId"] = video_id
                return yt_result
            first_plain = _as_plain(yt_result)

        if titles_to_try and artists:
            lrclib = self._lrclib(titles_to_try, artists, duration_sec)
            if lrclib:
                if lrclib.get("hasTimestamps") and synced_for(lrclib["lines"], duration_sec):
                    lrclib["videoId"] = video_id
                    return lrclib
                if first_plain is None:
                    first_plain = _as_plain(lrclib)

        if first_plain is not None:
            first_plain["videoId"] = video_id
            return first_plain
        return _no_lyrics(video_id)

    def _youtube(self, video_id: str) -> dict[str, Any] | None:
        if self.yt is None:
            return None
        try:
            raw = self.yt.lyrics(video_id)
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        source = raw.get("source")
        if not isinstance(source, str) or not source.strip():
            source = "YouTube Music"
        if source.lower().startswith("source:"):
            source = source.split(":", 1)[1].strip() or "YouTube Music"
        if isinstance(raw.get("lines"), list):
            has_timestamps = raw.get("hasTimestamps") is True or str(raw.get("hasTimestamps")).lower() in ("true", "1", "yes")
            lines = _normalize_lines(raw.get("lines"), has_timestamps=has_timestamps)
            has_synced = has_timestamps and any(line.get("start") is not None for line in lines)
            if not lines:
                return None
            plain = "\n".join(str(line.get("text") or "") for line in lines)
            return {
                "lines": lines,
                "plain": plain if not has_synced else "",
                "source": source,
                "provider": "youtube",
                "hasTimestamps": has_synced,
            }
        raw_lines = raw.get("lyrics")
        if isinstance(raw_lines, str) and raw_lines.strip():
            return {
                "lines": plain_lines(raw_lines),
                "plain": raw_lines.strip(),
                "source": source,
                "provider": "youtube",
                "hasTimestamps": False,
            }
        return None

    # ── LRCLIB ───────────────────────────────────────────────────────────────
    def _fetch_json(self, url: str) -> Any:
        try:
            raw = self._fetch(url)
        except Exception:
            return None
        if raw is None:
            return None
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode("utf-8", errors="replace")
            except Exception:
                return None
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                return None
            try:
                return json.loads(text)
            except ValueError:
                return None
        return raw if isinstance(raw, (dict, list)) else None

    def _lrclib(self, titles: list[str], artists: list[str], duration_sec: int) -> dict[str, Any] | None:
        query_artist = _first_artist(artists[0])
        enc_artist = quote_plus(query_artist)

        for wanted_title in titles:
            query_title = _clean_title(wanted_title)
            enc_title = quote_plus(query_title)

            urls: list[str] = []
            if duration_sec > 0:
                urls.append(f"{LRCLIB_GET}?artist_name={enc_artist}&track_name={enc_title}&duration={duration_sec}")
            urls.append(f"{LRCLIB_GET}?artist_name={enc_artist}&track_name={enc_title}")

            seen_urls: set[str] = set()
            for url in urls:
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                data = self._fetch_json(url)
                if not isinstance(data, dict):
                    continue
                if not self._record_matches(data, [wanted_title], artists, duration_sec):
                    continue
                answer = self._answer(data)
                # An instrumental is an answer: this song has no words.
                if answer is None:
                    return None
                return answer

            search_url = f"{LRCLIB_SEARCH}?q={quote_plus(f'{query_artist} {query_title}'.strip())}"
            data = self._fetch_json(search_url)
            if isinstance(data, list):
                for record in data:
                    if not isinstance(record, dict):
                        continue
                    if not self._record_matches(record, [wanted_title], artists, duration_sec):
                        continue
                    answer = self._answer(record)
                    if answer is not None:
                        return answer
        return None

    @staticmethod
    def _record_matches(
        record: dict[str, Any],
        titles: list[str],
        artists: list[str],
        duration_sec: int,
    ) -> bool:
        found_title = record.get("trackName") or record.get("name") or ""
        extra_artists = record.get("artists") if isinstance(record.get("artists"), list) else []
        found_artists = [
            value for value in (
                record.get("artistName"),
                *extra_artists,
            )
            if value
        ]
        if not found_artists:
            return False
        found_duration = record.get("duration") or 0
        # Try the main title and any aliases; the strict matcher checks the rest.
        for wanted_title in titles:
            if accepts(
                wanted_title,
                artists,
                duration_sec,
                found_title,
                found_artists,
                found_duration,
            ):
                return True
        return False

    @staticmethod
    def _answer(record: dict[str, Any]) -> dict[str, Any] | None:
        instrumental = record.get("instrumental")
        if instrumental is True or str(instrumental).strip().lower() in ("true", "1", "yes"):
            return None
        synced_raw = record.get("syncedLyrics")
        synced = parse_lrc(synced_raw) if isinstance(synced_raw, str) and synced_raw.strip() else []
        plain = record.get("plainLyrics")
        plain_text = plain.strip() if isinstance(plain, str) and plain.strip() else ""
        if not synced and not plain_text:
            return None
        if synced:
            lines = synced
            has_synced = True
            if not plain_text:
                plain_text = "\n".join(str(line.get("text") or "") for line in synced)
        else:
            lines = plain_lines(plain_text)
            has_synced = False
        return {
            "lines": lines,
            "plain": plain_text,
            "source": "LRCLIB",
            "provider": "lrclib",
            "hasTimestamps": has_synced,
        }
