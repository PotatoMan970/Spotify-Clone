from __future__ import annotations

import unittest

from musify import models


class ModelTests(unittest.TestCase):
    def test_hi_res_rewrites_only_youtube_image_sizes(self) -> None:
        url = "https://lh3.googleusercontent.com/abc=w60-h60-l90-rj"
        self.assertEqual(models.hi_res(url), "https://lh3.googleusercontent.com/abc=w544-h544-l90-rj")
        self.assertEqual(models.hi_res("https://i.ytimg.com/vi/x/mqdefault.jpg"), "https://i.ytimg.com/vi/x/mqdefault.jpg")
        self.assertEqual(models.hi_res(""), "")
        self.assertEqual(models.hi_res(None), "")

    def test_parse_duration_and_text(self) -> None:
        self.assertEqual(models.parse_duration(214), 214)
        self.assertEqual(models.parse_duration(214.9), 214)
        self.assertEqual(models.parse_duration("3:34"), 214)
        self.assertEqual(models.parse_duration("1:02:03"), 3723)
        self.assertEqual(models.parse_duration(" 90 "), 90)
        self.assertEqual(models.parse_duration("bad"), 0)
        self.assertEqual(models.parse_duration(None), 0)
        self.assertEqual(models.parse_duration(True), 0)
        self.assertEqual(models.parse_duration("1:bad:3"), 0)
        self.assertEqual(models.duration_text(214), "3:34")
        self.assertEqual(models.duration_text(3723), "1:02:03")
        self.assertEqual(models.duration_text(-5), "0:00")

    def test_pick_thumbnail_prefers_largest(self) -> None:
        thumbs = [
            {"url": "https://lh3.googleusercontent.com/small=w60-h60", "width": 60, "height": 60},
            {"url": "https://lh3.googleusercontent.com/big=w300-h300", "width": 300, "height": 300},
            {"url": "", "width": 999, "height": 999},
        ]
        self.assertEqual(models.pick_thumbnail(thumbs), "https://lh3.googleusercontent.com/big=w544-h544")
        self.assertEqual(models.pick_thumbnail([]), "")
        self.assertEqual(models.pick_thumbnail({"url": "https://x/one", "width": 1, "height": 1}), "https://x/one")

    def test_normalize_artists(self) -> None:
        artists = models.normalize_artists(["Daft Punk", {"name": "daft punk"}, {"name": "Guest", "channelId": "UC2"}, {}])
        self.assertEqual(artists, [{"name": "Daft Punk", "id": ""}, {"name": "Guest", "id": "UC2"}])
        self.assertEqual(models.artist_line(artists), "Daft Punk, Guest")
        self.assertEqual(models.artist_line([]), "Unknown artist")
        self.assertEqual(models.normalize_artists(None), [])

    def test_normalize_track(self) -> None:
        raw = {
            "videoId": "abc123",
            "title": "Around the World",
            "artists": [{"name": "Daft Punk", "id": "UC1"}],
            "album": {"name": "Homework", "id": "MPREb_1"},
            "duration": "7:09",
            "thumbnails": [{"url": "https://lh3.googleusercontent.com/x=w60-h60", "width": 60, "height": 60}],
        }
        track = models.normalize_track(raw)
        self.assertEqual(track["type"], "track")
        self.assertEqual(track["id"], "abc123")
        self.assertEqual(track["artist"], "Daft Punk")
        self.assertEqual(track["album"], {"id": "MPREb_1", "name": "Homework"})
        self.assertEqual(track["duration"], 429)
        self.assertTrue(track["thumbnail"].endswith("=w544-h544"))
        self.assertEqual(track["thumbnailUrl"], track["thumbnail"])
        self.assertEqual(track["title"], "Around the World")
        self.assertFalse(track["isExplicit"])
        self.assertIsNone(models.normalize_track({"videoId": "", "title": "x"}))
        self.assertIsNone(models.normalize_track({"videoId": "x"}))
        self.assertIsNone(models.normalize_track("nope"))  # type: ignore[arg-type]

    def test_normalize_track_fallbacks(self) -> None:
        track = models.normalize_track(
            {"videoId": "abc123", "title": "Song", "duration_seconds": 100},
            fallback_album={"id": "MPREb_2", "name": "Fallback"},
            fallback_thumbnail="https://example/fallback.jpg",
        )
        self.assertEqual(track["album"], {"id": "MPREb_2", "name": "Fallback"})
        self.assertEqual(track["thumbnail"], "https://example/fallback.jpg")
        self.assertEqual(track["duration"], 100)
        self.assertEqual(track["artist"], "Unknown artist")
        # With no fallback thumbnail, YouTube's own thumbnail URL is built.
        track = models.normalize_track({"videoId": "abc123", "title": "Song"})
        self.assertEqual(track["thumbnail"], "https://i.ytimg.com/vi/abc123/mqdefault.jpg")

    def test_normalize_album_artist_playlist(self) -> None:
        album = models.normalize_album({"browseId": "MPREb_1", "title": "Discovery", "artists": [{"name": "Daft Punk"}], "year": 2001, "trackCount": 14})
        self.assertEqual((album["type"], album["id"], album["title"], album["year"], album["trackCount"]), ("album", "MPREb_1", "Discovery", "2001", 14))
        self.assertEqual(album["artist"], "Daft Punk")
        self.assertIsNone(models.normalize_album({"title": "No id"}))

        artist = models.normalize_artist({"channelId": "UC1", "name": "Björk", "subscribers": "2M", "thumbnails": [{"url": "https://x/a", "width": 1, "height": 1}]})
        self.assertEqual((artist["type"], artist["id"], artist["title"], artist["name"], artist["subscribers"]), ("artist", "UC1", "Björk", "Björk", "2M"))
        self.assertEqual(artist["thumbnail"], "https://x/a")
        self.assertIsNone(models.normalize_artist({"name": "No id"}))

        playlist = models.normalize_playlist({"playlistId": "PL1", "title": "Mix", "author": {"name": "Someone"}, "itemCount": 5, "description": "Nice"})
        self.assertEqual((playlist["type"], playlist["id"], playlist["author"], playlist["trackCount"]), ("playlist", "PL1", "Someone", 5))
        self.assertEqual(playlist["description"], "Nice")
        playlist = models.normalize_playlist({"id": "PL2", "name": "Name only", "author": "Plain"})
        self.assertEqual((playlist["title"], playlist["author"]), ("Name only", "Plain"))
        self.assertIsNone(models.normalize_playlist({"title": "No id"}))

    def test_track_from_local_validates_and_drops_unknown_fields(self) -> None:
        track = models.track_from_local({
            "id": "abc123", "title": " Song ", "artist": "Daft Punk", "duration": "3:34",
            "addedAt": "2026-01-01T00:00:00Z", "evil": "dropped", "thumbnail": "x" * 2000,
        })
        self.assertEqual(track["title"], "Song")
        self.assertEqual(track["duration"], 214)
        self.assertEqual(track["addedAt"], "2026-01-01T00:00:00Z")
        self.assertNotIn("evil", track)
        self.assertEqual(len(track["thumbnail"]), 1000)
        self.assertEqual(track["artist"], "Daft Punk")
        for bad in (None, [], {"id": "x", "title": ""}, {"id": "../x", "title": "y"}, {"id": "a b", "title": "y"}):
            with self.assertRaises(ValueError):
                models.track_from_local(bad)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
