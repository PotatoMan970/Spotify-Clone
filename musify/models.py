"""Small, pure helpers that turn YouTube Music answers into the app's shapes.

Keeping these functions free of network and storage makes every field rule easy
to test. Track, album, artist and playlist payloads all share a `type` key so
the browser can draw a card without knowing where the item came from.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

IMAGE_SIZE_RE = re.compile(r"=w\d+-h\d+")
THUMB_SIZE_RE = re.compile(r"/s\d+-c")


def hi_res(url: str | None) -> str:
    """Ask YouTube's image CDN for a 544px copy of a thumbnail."""
    if not url:
        return ""
    url = str(url)
    if "googleusercontent.com" in url or "ggpht.com" in url:
        return IMAGE_SIZE_RE.sub("=w544-h544", url, count=1)
    return url


def youtube_thumbnail(video_id: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg" if video_id else ""


def pick_thumbnail(thumbnails: Any) -> str:
    if not thumbnails:
        return ""
    if isinstance(thumbnails, dict):
        thumbnails = [thumbnails]
    best: dict[str, Any] | None = None
    best_area = -1
    for thumb in thumbnails:
        if not isinstance(thumb, dict) or not thumb.get("url"):
            continue
        area = int(thumb.get("width") or 0) * int(thumb.get("height") or 0)
        if area >= best_area:
            best, best_area = thumb, area
    return hi_res(best.get("url")) if best else ""


def parse_duration(value: Any) -> int:
    """Accepts 214, "3:34", "1:02:03" and returns seconds."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    if not isinstance(value, str):
        return 0
    text = value.strip()
    if not text:
        return 0
    try:
        return max(0, int(float(text)))
    except ValueError:
        pass
    seconds = 0
    for part in text.split(":"):
        try:
            seconds = seconds * 60 + int(part)
        except ValueError:
            return 0
    return seconds


def duration_text(seconds: Any) -> str:
    seconds = max(0, int(seconds or 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def normalize_artists(value: Any) -> list[dict[str, str]]:
    if not value:
        return []
    if isinstance(value, (str, dict)):
        value = [value]
    artists: list[dict[str, str]] = []
    seen: set[str] = set()
    for artist in value:
        if isinstance(artist, str):
            name, artist_id = artist, ""
        elif isinstance(artist, dict):
            name = str(artist.get("name") or artist.get("title") or "").strip()
            artist_id = str(artist.get("id") or artist.get("channelId") or "")
        else:
            continue
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        artists.append({"name": name, "id": artist_id})
    return artists


def artist_line(artists: Iterable[dict[str, Any]]) -> str:
    names = [str(a.get("name")) for a in artists if a.get("name")]
    return ", ".join(names) if names else "Unknown artist"


def normalize_album_ref(value: Any) -> dict[str, str] | None:
    if isinstance(value, str) and value.strip():
        return {"id": "", "name": value.strip()}
    if isinstance(value, dict) and value.get("name"):
        return {"id": str(value.get("id") or value.get("browseId") or ""), "name": str(value["name"])}
    return None


def normalize_track(
    raw: dict[str, Any],
    *,
    fallback_album: dict[str, str] | None = None,
    fallback_thumbnail: str = "",
) -> dict[str, Any] | None:
    """Turn a song, video or watch-playlist row into our track shape."""
    if not isinstance(raw, dict):
        return None
    video_id = str(raw.get("videoId") or raw.get("id") or "").strip()
    title = str(raw.get("title") or raw.get("name") or "").strip()
    if not video_id or not title:
        return None

    artists = normalize_artists(raw.get("artists") or raw.get("artist"))
    album = normalize_album_ref(raw.get("album")) or fallback_album
    thumb = pick_thumbnail(raw.get("thumbnails") or raw.get("thumbnail"))
    if not thumb:
        thumb = fallback_thumbnail or youtube_thumbnail(video_id)
    duration = parse_duration(
        raw.get("duration_seconds")
        if raw.get("duration_seconds") is not None
        else raw.get("duration", raw.get("length", 0))
    )
    return {
        "type": "track",
        "id": video_id,
        "videoId": video_id,
        "title": title,
        "artists": artists,
        "artist": artist_line(artists),
        "album": album,
        "duration": duration,
        "thumbnail": thumb,
        "thumbnailUrl": thumb,
        "isExplicit": bool(raw.get("isExplicit", False)),
    }


def normalize_album(raw: dict[str, Any], *, fallback_thumbnail: str = "") -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    album_id = str(raw.get("browseId") or raw.get("id") or "").strip()
    title = str(raw.get("title") or raw.get("name") or "").strip()
    if not album_id or not title:
        return None
    artists = normalize_artists(raw.get("artists") or raw.get("artist"))
    thumb = pick_thumbnail(raw.get("thumbnails")) or fallback_thumbnail
    year = raw.get("year")
    return {
        "type": "album",
        "id": album_id,
        "title": title,
        "artists": artists,
        "artist": artist_line(artists),
        "thumbnail": thumb,
        "thumbnailUrl": thumb,
        "year": str(year) if year else "",
        "trackCount": int(raw.get("trackCount") or raw.get("itemCount") or 0),
    }


def normalize_artist(raw: dict[str, Any], *, fallback_thumbnail: str = "") -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    # Search answers are not uniform: the artists filter gives {artist, browseId},
    # a "Top result" gives {artists: [{name, id}]}, and home shelves give
    # {name, browseId}. Accept all three shapes.
    artist_refs = [a for a in (raw.get("artists") or []) if isinstance(a, dict)]
    artist_id = str(raw.get("browseId") or raw.get("channelId") or raw.get("id") or "").strip()
    name = str(raw.get("name") or raw.get("artist") or raw.get("title") or "").strip()
    if not artist_id:
        artist_id = next((str(a.get("id") or "").strip() for a in artist_refs if a.get("id")), "")
    if not name:
        name = next((str(a.get("name") or "").strip() for a in artist_refs if a.get("name")), "")
    if not artist_id or not name:
        return None
    thumb = pick_thumbnail(raw.get("thumbnails")) or fallback_thumbnail
    return {
        "type": "artist",
        "id": artist_id,
        "title": name,
        "name": name,
        "thumbnail": thumb,
        "thumbnailUrl": thumb,
        "subscribers": str(raw.get("subscribers") or ""),
    }


def normalize_playlist(raw: dict[str, Any], *, fallback_thumbnail: str = "") -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    playlist_id = str(
        raw.get("playlistId") or raw.get("id") or raw.get("browseId") or ""
    ).strip()
    title = str(raw.get("title") or raw.get("name") or "").strip()
    if not playlist_id or not title:
        return None
    thumb = pick_thumbnail(raw.get("thumbnails")) or fallback_thumbnail
    author_raw = raw.get("author")
    if isinstance(author_raw, dict):
        author = str(author_raw.get("name") or "")
    else:
        author = str(author_raw or "")
    return {
        "type": "playlist",
        "id": playlist_id,
        "title": title,
        "author": author,
        "description": str(raw.get("description") or ""),
        "thumbnail": thumb,
        "thumbnailUrl": thumb,
        "trackCount": int(raw.get("trackCount") or raw.get("itemCount") or 0),
    }


def track_from_local(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate a track posted by the browser. Unknown fields are dropped."""
    if not isinstance(raw, dict):
        raise ValueError("track must be an object")
    video_id = str(raw.get("id") or raw.get("videoId") or "").strip()
    title = str(raw.get("title") or "").strip()
    if not video_id or not title:
        raise ValueError("track needs an id and a title")
    if len(video_id) > 64 or not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
        raise ValueError("track id is not valid")
    artists = normalize_artists(raw.get("artists") or raw.get("artist"))
    thumb = str(raw.get("thumbnail") or raw.get("thumbnailUrl") or youtube_thumbnail(video_id))
    album = normalize_album_ref(raw.get("album"))
    track = {
        "type": "track",
        "id": video_id,
        "videoId": video_id,
        "title": title[:300],
        "artists": artists,
        "artist": artist_line(artists),
        "album": album,
        "duration": parse_duration(raw.get("duration")),
        "thumbnail": thumb[:1000],
        "thumbnailUrl": thumb[:1000],
        "isExplicit": bool(raw.get("isExplicit", False)),
    }
    added_at = raw.get("addedAt")
    if isinstance(added_at, str) and added_at:
        track["addedAt"] = added_at
    return track
