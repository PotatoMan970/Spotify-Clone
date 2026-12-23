from __future__ import annotations

import json
import unittest
from typing import Any

from musify.lyrics import (
    LyricsService, accepts, parse_lrc, plain_lines, strip_version, synced_for,
)


LRC = """[ar:Daft Punk]
[ti:The Game of Love]
[00:00.00]♪
[00:41.47]There is a game of love <00:41.90>in your eyes
[00:45.00][00:50.00]Chorus line
[01:02]No fraction
[00:45.0]Another stamp
"""


class FakeYT:
    def __init__(self, *, lyrics: dict | None = None, brief: dict | None = None):
        self.lyrics_data = lyrics or {"lines": [], "source": None, "hasTimestamps": False}
        self.brief = brief
        self.lyrics_calls: list[str] = []
        self.brief_calls: list[str] = []

    def lyrics(self, video_id: str) -> dict[str, Any]:
        self.lyrics_calls.append(video_id)
        return self.lyrics_data

    def track_brief(self, video_id: str):
        self.brief_calls.append(video_id)
        return self.brief


class FakeLRCLIB:
    """Answers URL patterns and records requests."""

    def __init__(self, record: dict | None = None, search: list[dict] | None = None, *, get_hit: bool = True):
        self.record = record
        self.search = search or []
        self.get_hit = get_hit
        self.urls: list[str] = []

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        if "/api/get" in url:
            if not self.get_hit or self.record is None:
                return json.dumps({"error": "not found"})
            return json.dumps(self.record)
        if "/api/search" in url:
            return json.dumps(self.search)
        return ""


class LrcParserTests(unittest.TestCase):
    def test_multiple_stamps_fractions_and_enhanced_word_tags(self) -> None:
        lines = parse_lrc(LRC)
        starts = [line["start"] for line in lines]
        self.assertEqual(starts, sorted(starts))
        texts = [line["text"] for line in lines]
        self.assertIn("There is a game of love in your eyes", texts)
        self.assertNotIn("<00:41.90>", " ".join(texts))
        # Two stamps on one line produce two lines with the same words.
        chorus = [line for line in lines if line["text"] == "Chorus line"]
        self.assertEqual([line["start"] for line in chorus], [45000, 50000])
        # One-digit fraction becomes tenths, no fraction becomes 0 ms.
        self.assertIn(45000, starts)
        self.assertIn(62000, starts)
        # Tag lines are skipped.
        self.assertNotIn("ar:Daft Punk", texts)

    def test_end_times_follow_the_next_distinct_start(self) -> None:
        lines = parse_lrc("[00:01.00]One\n[00:01.00]One again\n[00:03.50]Two")
        self.assertEqual(lines[0]["end"], 3500)
        self.assertEqual(lines[1]["end"], 3500)
        self.assertIsNone(lines[2]["end"])

    def test_plain_lines_strips_outer_blanks(self) -> None:
        lines = plain_lines("\nLa la\n\nla\n")
        self.assertEqual([line["text"] for line in lines], ["La la", "la"])
        self.assertTrue(all(line["start"] is None for line in lines))


class MatchingTests(unittest.TestCase):
    def test_version_tags_are_ignored(self) -> None:
        self.assertEqual(strip_version("Hells Bells - Remastered 2003"), "Hells Bells")
        self.assertEqual(strip_version("One More Time (Radio Edit)"), "One More Time")
        self.assertEqual(strip_version("Song [Live]"), "Song")
        # A real subtitle is not a version tag.
        self.assertIsNone(strip_version("Another Brick in the Wall (Part II)"))

    def test_accepts_same_song_with_accents_and_artists(self) -> None:
        self.assertTrue(accepts("Hells Bells", ["AC/DC"], 312, "Hells Bells - Remastered 2003", ["AC/DC"], 310))
        self.assertTrue(accepts("Jóga", ["Björk"], 305, "Joga", ["Bjork"], 305))
        self.assertTrue(accepts("Dancing in the Dark", ["Bruce Springsteen"], 0, "Dancing in the Dark", ["Bruce Springsteen & The E Street Band"], 0))
        self.assertTrue(accepts("Song", ["Artist"], 0, "Song", ["Artist"], 0))

    def test_rejects_another_song_or_artist_or_duration(self) -> None:
        self.assertFalse(accepts("Hello", ["Adele"], 295, "Hello", ["Lionel Richie"], 0))
        self.assertFalse(accepts("Hello", ["The Beatles"], 0, "Hello, Goodbye", ["The Beatles"], 0))
        self.assertFalse(accepts("Irasshaimase", ["Kerusu"], 150, "Koi no Yokan", ["Some Other Band"], 240))
        self.assertFalse(accepts("Song", ["Artist"], 180, "Song", ["Artist"], 200))
        self.assertFalse(accepts("Song", [], 0, "Song", ["Artist"], 0))
        self.assertFalse(accepts("Song", ["Artist"], 0, "Song", [], 0))

    def test_synced_for_rejects_timings_past_the_song_end(self) -> None:
        lines = parse_lrc("[00:10.00]a\n[03:30.00]b")
        self.assertTrue(synced_for(lines, 215))
        self.assertFalse(synced_for(lines, 180))
        self.assertTrue(synced_for(lines, 0))
        self.assertFalse(synced_for(plain_lines("plain"), 180))


class LyricsServiceTests(unittest.TestCase):
    def test_youtube_synced_wins_without_calling_lrclib(self) -> None:
        yt = FakeYT(lyrics={
            "lines": [{"text": "♪", "start": 0, "end": 1000}, {"text": "Hi", "start": 1000, "end": None}],
            "source": "Source: Musixmatch",
            "hasTimestamps": True,
        })
        fetch = FakeLRCLIB(record={})
        service = LyricsService(yt=yt, fetch=fetch)
        result = service.get("vid1", title="Song", artist="Artist", duration=200)
        self.assertEqual(result["source"], "Musixmatch")
        self.assertEqual(result["provider"], "youtube")
        self.assertTrue(result["hasTimestamps"])
        self.assertEqual(result["lines"][1]["text"], "Hi")
        self.assertEqual(fetch.urls, [])

    def test_youtube_plain_plus_lrclib_synced_prefers_synced(self) -> None:
        yt = FakeYT(lyrics={"lines": [{"text": "plain words", "start": None, "end": None}], "source": "YouTube Music", "hasTimestamps": False})
        record = {
            "trackName": "Song - Remastered", "artistName": "Artist", "duration": 202,
            "plainLyrics": "plain words", "syncedLyrics": "[00:01.00]plain words\n[00:05.50]more",
            "instrumental": False,
        }
        fetch = FakeLRCLIB(record=record)
        service = LyricsService(yt=yt, fetch=fetch)
        result = service.get("vid1", title="Song", artist="Artist", duration=200)
        self.assertEqual(result["source"], "LRCLIB")
        self.assertTrue(result["hasTimestamps"])
        self.assertEqual([l["start"] for l in result["lines"]], [1000, 5500])
        self.assertIn("duration=200", fetch.urls[0])
        self.assertIn("artist_name=Artist", fetch.urls[0])
        self.assertIn("track_name=Song", fetch.urls[0])

    def test_lrclib_rejects_unrelated_title_and_uses_search_match(self) -> None:
        yt = FakeYT()
        wrong = {"trackName": "Hello, Goodbye", "artistName": "Artist", "duration": 200, "syncedLyrics": "[00:01.00]wrong"}
        right = {"trackName": "Song", "artistName": "Artist", "duration": 201, "plainLyrics": "right words"}
        fetch = FakeLRCLIB(record=wrong, search=[wrong, right], get_hit=False)
        service = LyricsService(yt=yt, fetch=fetch)
        result = service.get("vid1", title="Song", artist="Artist", duration=200)
        # get had no accepted record, search skipped wrong and accepted right plain.
        self.assertEqual(result["source"], "LRCLIB")
        self.assertFalse(result["hasTimestamps"])
        self.assertEqual(result["lines"][0]["text"], "right words")
        self.assertTrue(any("/api/search?q=" in url for url in fetch.urls))

    def test_instrumental_returns_no_lyrics(self) -> None:
        yt = FakeYT()
        record = {"trackName": "Song", "artistName": "Artist", "duration": 200, "instrumental": True, "plainLyrics": "should not appear"}
        fetch = FakeLRCLIB(record=record)
        service = LyricsService(yt=yt, fetch=fetch)
        result = service.get("vid1", title="Song", artist="Artist", duration=200)
        self.assertEqual(result["lines"], [])
        self.assertEqual(result["source"], None)
        self.assertFalse(result["hasTimestamps"])

    def test_timings_past_song_end_fall_back_to_text(self) -> None:
        yt = FakeYT()
        record = {
            "trackName": "Song", "artistName": "Artist", "duration": 200,
            "syncedLyrics": "[00:10.00]first\n[05:00.00]way too late",
        }
        fetch = FakeLRCLIB(record=record)
        service = LyricsService(yt=yt, fetch=fetch)
        result = service.get("vid1", title="Song", artist="Artist", duration=200)
        self.assertEqual(result["source"], "LRCLIB")
        self.assertFalse(result["hasTimestamps"])
        self.assertEqual([l["text"] for l in result["lines"]], ["first", "way too late"])

    def test_metadata_is_read_from_track_brief_when_query_is_empty(self) -> None:
        yt = FakeYT(
            lyrics={"lines": [], "hasTimestamps": False},
            brief={"id": "vid1", "title": "Around the World", "artist": "Daft Punk", "duration": 429},
        )
        record = {"trackName": "Around the World", "artistName": "Daft Punk", "duration": 429, "syncedLyrics": "[00:00.50]Around the world"}
        fetch = FakeLRCLIB(record=record)
        service = LyricsService(yt=yt, fetch=fetch)
        result = service.get("vid1")
        self.assertEqual(yt.brief_calls, ["vid1"])
        self.assertTrue(result["hasTimestamps"])
        self.assertIn("duration=429", fetch.urls[0])

    def test_cache_returns_same_result_without_new_requests(self) -> None:
        yt = FakeYT(lyrics={"lines": [{"text": "Hi", "start": 0, "end": None}], "source": "YouTube Music", "hasTimestamps": True})
        service = LyricsService(yt=yt, fetch=FakeLRCLIB())
        first = service.get("vid1", title="Song", artist="Artist", duration=200)
        second = service.get("vid1", title="Song", artist="Artist", duration=200)
        self.assertEqual(first, second)
        self.assertEqual(len(yt.lyrics_calls), 1)

    def test_legacy_lyrics_string_from_youtube_is_plain_text(self) -> None:
        class LegacyYT:
            def lyrics(self, video_id):
                return {"videoId": video_id, "hasTimestamps": False, "lyrics": "La la la"}

        service = LyricsService(yt=LegacyYT(), fetch=FakeLRCLIB())
        result = service.get("vid1")
        self.assertFalse(result["hasTimestamps"])
        self.assertEqual(result["lines"][0]["text"], "La la la")

    def test_network_error_degrades_to_youtube_plain(self) -> None:
        yt = FakeYT(lyrics={"lines": [{"text": "plain", "start": None, "end": None}], "source": "YouTube Music", "hasTimestamps": False})

        def broken(url: str):
            raise OSError("offline")

        service = LyricsService(yt=yt, fetch=broken)
        result = service.get("vid1", title="Song", artist="Artist", duration=200)
        self.assertFalse(result["hasTimestamps"])
        self.assertEqual(result["lines"][0]["text"], "plain")


if __name__ == "__main__":
    unittest.main()
