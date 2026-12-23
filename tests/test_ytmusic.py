from __future__ import annotations

import unittest

from musify.audio import AudioError
from musify.ytmusic import UpstreamError, YTMusicService


def song(video_id: str, title: str, *, with_meta: bool) -> dict:
    item = {"resultType": "song", "videoId": video_id, "title": title, "duration": "3:00", "duration_seconds": 180}
    if with_meta:
        item["artists"] = [{"name": "Daft Punk", "id": "UCdaft"}]
        item["album"] = {"name": "Discovery", "id": "MPREb_1"}
    return item


class SearchClient:
    """Mimics the shapes ytmusicapi returns for mixed and filtered search."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.unfiltered = [
            {"resultType": "artist", "category": "Top result", "subscribers": "75.7M",
             "artists": [{"name": "Daft Punk", "id": "UCdaft"}], "thumbnails": []},
            song("v1", "One More Time", with_meta=False),
            song("v2", "Aerodynamic", with_meta=False),
            {"resultType": "album", "browseId": "MPREb_1", "title": "Discovery",
             "artists": [{"name": "Daft Punk", "id": "UCdaft"}], "year": "2001", "thumbnails": []},
            {"resultType": "artist", "browseId": "UCother", "artist": "Kavinsky", "thumbnails": []},
            {"resultType": "video", "videoId": "v2", "title": "Aerodynamic (Video)", "thumbnails": []},
            {"resultType": "playlist", "browseId": "VLPL1", "title": "Daft Punk Mix",
             "author": "Someone", "itemCount": 10, "thumbnails": []},
        ]
        self.filtered = [
            song("v1", "One More Time", with_meta=True),
            song("v2", "Aerodynamic", with_meta=True),
            song("v3", "Digital Love", with_meta=True),
            song("v1", "One More Time (duplicate)", with_meta=True),
        ]

    def search(self, query, filter=None, limit=20):
        self.calls.append((query, filter, limit))
        if filter == "songs":
            return self.filtered
        return self.unfiltered


class SearchServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = SearchClient()
        self.service = YTMusicService(client=self.client)

    def test_mixed_search_enriches_songs_from_songs_filter(self) -> None:
        data = self.service.search("daft punk", "all")
        self.assertEqual([c[1] for c in self.client.calls], [None, "songs"])
        # The mixed "Top result" artist shape keeps its name and id.
        self.assertEqual((data["top"]["type"], data["top"]["id"], data["top"]["name"]), ("artist", "UCdaft", "Daft Punk"))
        self.assertEqual(data["top"]["subscribers"], "75.7M")
        # Songs come from the songs filter, so artists and album are present.
        self.assertEqual([s["id"] for s in data["songs"]], ["v1", "v2", "v3"])
        self.assertEqual(data["songs"][0]["artist"], "Daft Punk")
        self.assertEqual(data["songs"][0]["album"], {"id": "MPREb_1", "name": "Discovery"})
        self.assertEqual(data["songs"][2]["title"], "Digital Love")
        # The video without artists gets the matching song's metadata.
        self.assertEqual(data["videos"][0]["artist"], "Daft Punk")
        # The artists-filter shape {"artist", "browseId"} is normalised too.
        artist = data["artists"][0]
        self.assertEqual((artist["id"], artist["name"], artist["title"]), ("UCother", "Kavinsky", "Kavinsky"))
        self.assertEqual(data["albums"][0]["id"], "MPREb_1")
        self.assertEqual(data["playlists"][0]["id"], "VLPL1")

    def test_mixed_search_with_complete_metadata_does_not_ask_twice(self) -> None:
        client = SearchClient()
        client.unfiltered[1] = song("v1", "One More Time", with_meta=True)
        client.unfiltered[2] = song("v2", "Aerodynamic", with_meta=True)
        service = YTMusicService(client=client)
        data = service.search("daft punk")
        self.assertEqual([c[1] for c in client.calls], [None])
        self.assertEqual(len(data["songs"]), 2)
        self.assertEqual(data["songs"][0]["artist"], "Daft Punk")

    def test_filtered_search_is_unchanged(self) -> None:
        data = self.service.search("daft punk", "songs")
        self.assertEqual([c[1] for c in self.client.calls], ["songs"])
        self.assertIsNone(data["top"])
        self.assertEqual([s["id"] for s in data["songs"]], ["v1", "v2", "v3", "v1"])
        # Results are cached under query + filter.
        self.service.search("Daft  Punk", "songs")
        self.assertEqual(len(self.client.calls), 1)

    def test_unknown_filter_falls_back_to_all(self) -> None:
        data = self.service.search("daft punk", "podcasts")
        self.assertEqual(data["filter"], "all")
        self.assertEqual([c[1] for c in self.client.calls], [None, "songs"])

    def test_empty_query_returns_empty_shape(self) -> None:
        data = self.service.search("   ")
        self.assertEqual(data["query"], "")
        self.assertIsNone(data["top"])
        self.assertEqual(self.client.calls, [])

    def test_songs_fallback_failure_keeps_unfiltered_results(self) -> None:
        def flaky(query, filter=None, limit=20):
            if filter == "songs":
                raise AudioError("songs filter failed")  # any exception should be tolerated
            return SearchClient().unfiltered

        client = SearchClient()
        client.search = flaky
        service = YTMusicService(client=client)
        data = service.search("daft punk")
        self.assertEqual([s["id"] for s in data["songs"]], ["v1", "v2"])
        self.assertEqual(data["top"]["name"], "Daft Punk")

    def test_upstream_failure_becomes_upstream_error(self) -> None:
        client = SearchClient()
        client.search = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom"))
        service = YTMusicService(client=client)
        with self.assertRaises(UpstreamError):
            service.search("daft punk")


if __name__ == "__main__":
    unittest.main()
