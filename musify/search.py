"""Accent-folding, word-order-independent ranking for local lists.

`bjork` finds Björk, and `moon dark side` finds The Dark Side of the Moon.
YouTube's search handles the online catalogue; this ranks what we already
store on the device.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Iterable

NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def fold(text: Any) -> str:
    """Lowercase, remove accents and punctuation, collapse whitespace."""
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold().replace("&", " and ")
    value = NON_WORD.sub(" ", value)
    return " ".join(value.split())


def tokens(query: str) -> list[str]:
    return [t for t in fold(query).split(" ") if t]


def score_text(text: str, query_tokens: list[str], full_query: str) -> float | None:
    """Return a score, or None when every query token is not present."""
    haystack = fold(text)
    if not haystack or any(token not in haystack for token in query_tokens):
        return None
    score = 0.0
    if full_query and haystack == full_query:
        score += 100
    elif full_query and haystack.startswith(full_query):
        score += 60
    elif full_query and full_query in haystack:
        score += 40
    hay_words = haystack.split()
    present_words = sum(1 for token in query_tokens if token in hay_words)
    score += present_words * 12
    if len(hay_words) == len(query_tokens):
        score += 8
    score -= min(len(hay_words), 80) * 0.05
    return score


def rank(
    items: Iterable[Any],
    query: str,
    *,
    fields: Callable[[Any], Iterable[Any]] | None = None,
    key: Callable[[Any], Any] | None = None,
) -> list[Any]:
    """Filter to matching items and order the best matches first.

    `fields` returns the searchable values for one item. When omitted the item
    itself is used. Ties keep the original order.
    """
    query_tokens = tokens(query)
    if not query_tokens:
        return list(items)
    full_query = " ".join(query_tokens)
    scored: list[tuple[float, int, Any]] = []
    for index, item in enumerate(items):
        values = fields(item) if fields is not None else [item]
        best: float | None = None
        parts: list[str] = []
        field_index = 0
        for value in values:
            if value is None:
                continue
            text = str(value)
            parts.append(text)
            current = score_text(text, query_tokens, full_query)
            if current is not None:
                # Earlier fields (title, then artist, then album) win ties.
                current -= field_index * 0.5
                if best is None or current > best:
                    best = current
            field_index += 1
        # A query may span fields: "bjork homogenic" matches a song by Björk
        # called Homogenic even though no single field holds both words.
        if len(parts) > 1:
            combined = score_text(" ".join(parts), query_tokens, full_query)
            if combined is not None:
                combined -= 0.25
                if best is None or combined > best:
                    best = combined
        if best is not None:
            scored.append((best, index, item))
    scored.sort(key=lambda row: (-row[0], row[1]))
    if key is not None:
        return [row[2] for row in scored]
    return [row[2] for row in scored]


def track_fields(track: dict[str, Any]) -> list[str]:
    fields = [str(track.get("title") or ""), str(track.get("artist") or "")]
    album = track.get("album")
    if isinstance(album, dict):
        fields.append(str(album.get("name") or ""))
    elif album:
        fields.append(str(album))
    for artist in track.get("artists") or []:
        if isinstance(artist, dict) and artist.get("name"):
            fields.append(str(artist["name"]))
    return fields


def entity_fields(item: dict[str, Any]) -> list[str]:
    fields = [str(item.get("title") or item.get("name") or ""), str(item.get("artist") or ""), str(item.get("author") or "")]
    for artist in item.get("artists") or []:
        if isinstance(artist, dict) and artist.get("name"):
            fields.append(str(artist["name"]))
    return fields
