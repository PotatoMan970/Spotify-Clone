from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from musify.store import LibraryStore, default_state


def make_track(n: int = 1) -> dict:
    return {
        "id": f"vid{n}",
        "title": f"Song {n}",
        "artist": "Artist",
        "artists": [{"name": "Artist", "id": "UCartist"}],
        "duration": 215,
        "thumbnail": f"https://i.ytimg.com/vi/vid{n}/mqdefault.jpg",
        "album": {"id": "MPREb_album", "name": "Album"},
    }


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state.json"
        self.store = LibraryStore(self.path)

    def test_defaults_and_persistence(self) -> None:
        self.assertEqual(self.store.snapshot(), default_state())
        self.assertFalse(self.path.exists())  # nothing written until something changes

    def test_toggle_like_adds_newest_first_and_removes(self) -> None:
        state, liked = self.store.toggle_like(make_track(1))
        self.assertTrue(liked)
        self.assertEqual([t["id"] for t in state["liked"]], ["vid1"])
        self.assertIn("addedAt", state["liked"][0])
        state, liked = self.store.toggle_like(make_track(2))
        self.assertTrue(liked)
        self.assertEqual([t["id"] for t in state["liked"]], ["vid2", "vid1"])
        state, liked = self.store.toggle_like({"id": "vid1", "title": "Song 1"})
        self.assertFalse(liked)
        self.assertNotIn("vid1", [t["id"] for t in state["liked"]])
        self.assertFalse(self.store.is_liked("vid1"))
        self.assertTrue(self.store.is_liked("vid2"))
        # A fresh store reads the same file.
        reloaded = LibraryStore(self.path)
        self.assertEqual([t["id"] for t in reloaded.snapshot()["liked"]], ["vid2"])

    def test_like_rejects_bad_tracks(self) -> None:
        with self.assertRaises(ValueError):
            self.store.toggle_like({"id": "", "title": "x"})
        with self.assertRaises(ValueError):
            self.store.toggle_like({"id": "../bad", "title": "x"})

    def test_playlist_lifecycle(self) -> None:
        playlist = self.store.create_playlist("  Road trip  ", "Songs for the car", make_track(1))
        pid = playlist["id"]
        self.assertTrue(pid.startswith("local-"))
        self.assertEqual(playlist["title"], "Road trip")
        self.assertEqual(playlist["trackCount"], 1)
        self.assertEqual(playlist["description"], "Songs for the car")
        self.assertEqual(playlist["thumbnail"], make_track(1)["thumbnail"])

        playlist = self.store.add_to_playlist(pid, make_track(2))
        playlist = self.store.add_to_playlist(pid, make_track(3), position=0)
        self.assertEqual([t["id"] for t in playlist["tracks"]], ["vid3", "vid1", "vid2"])
        self.assertEqual(playlist["trackCount"], 3)
        self.assertEqual(playlist["thumbnail"], make_track(3)["thumbnail"])

        playlist = self.store.remove_from_playlist(pid, "vid1", index=1)
        self.assertEqual([t["id"] for t in playlist["tracks"]], ["vid3", "vid2"])
        # Mismatched index still removes by video id.
        playlist = self.store.remove_from_playlist(pid, "vid3", index=0)
        self.assertEqual([t["id"] for t in playlist["tracks"]], ["vid2"])
        with self.assertRaises(KeyError):
            self.store.remove_from_playlist(pid, "missing")

        playlist = self.store.reorder_playlist(pid, 0, 0)
        self.assertEqual(playlist["trackCount"], 1)
        with self.assertRaises(ValueError):
            self.store.reorder_playlist(pid, 0, 5)

        playlist = self.store.update_playlist(pid, name="New name", description="New description")
        self.assertEqual((playlist["title"], playlist["name"]), ("New name", "New name"))
        self.assertEqual(playlist["description"], "New description")
        with self.assertRaises(ValueError):
            self.store.update_playlist(pid, name="   ")

        self.store.delete_playlist(pid)
        remaining = self.store.snapshot()["playlists"]
        self.assertEqual([p["id"] for p in remaining], ["disliked-songs"])
        with self.assertRaises(KeyError):
            self.store.delete_playlist(pid)

    def test_toggle_dislike_and_managed_playlist(self) -> None:
        state, disliked = self.store.toggle_dislike(make_track(1))
        self.assertTrue(disliked)
        self.assertEqual([t["id"] for t in state["disliked"]], ["vid1"])
        special = next(p for p in state["playlists"] if p["id"] == "disliked-songs")
        self.assertEqual((special["title"], special["trackCount"]), ("Disliked Songs", 1))
        self.assertEqual([t["id"] for t in special["tracks"]], ["vid1"])
        # Liking the same song removes the dislike and the playlist entry.
        state, liked = self.store.toggle_like(make_track(1))
        self.assertTrue(liked)
        self.assertEqual(state["disliked"], [])
        special = next(p for p in state["playlists"] if p["id"] == "disliked-songs")
        self.assertEqual(special["trackCount"], 0)
        # Disliking a liked song removes the like.
        self.store.toggle_like(make_track(2))
        state, disliked = self.store.toggle_dislike(make_track(2))
        self.assertTrue(disliked)
        self.assertEqual([t["id"] for t in state["liked"]], ["vid1"])
        self.assertNotIn("vid2", [t["id"] for t in state["liked"]])
        state, disliked = self.store.toggle_dislike(make_track(2))
        self.assertFalse(disliked)
        self.assertEqual(state["disliked"], [])
        # The managed playlist can not be renamed, deleted, reordered or added to by hand.
        with self.assertRaises(ValueError):
            self.store.delete_playlist("disliked-songs")
        with self.assertRaises(ValueError):
            self.store.update_playlist("disliked-songs", name="Other")
        with self.assertRaises(ValueError):
            self.store.add_to_playlist("disliked-songs", make_track(3))
        with self.assertRaises(ValueError):
            self.store.reorder_playlist("disliked-songs", 0, 0)

    def test_playlist_reorder_and_thumbnail_refresh(self) -> None:
        pid = self.store.create_playlist("List")["id"]
        for n in (1, 2, 3):
            self.store.add_to_playlist(pid, make_track(n))
        playlist = self.store.reorder_playlist(pid, 2, 0)
        self.assertEqual([t["id"] for t in playlist["tracks"]], ["vid3", "vid1", "vid2"])
        self.assertEqual(playlist["thumbnail"], make_track(3)["thumbnail"])
        playlist = self.store.remove_from_playlist(pid, "vid3", index=0)
        self.assertEqual(playlist["thumbnail"], make_track(1)["thumbnail"])
        playlist = self.store.remove_from_playlist(pid, "vid1")
        playlist = self.store.remove_from_playlist(pid, "vid2")
        self.assertEqual(playlist["thumbnail"], "")
        self.assertEqual(playlist["trackCount"], 0)

    def test_toggle_album_and_artist(self) -> None:
        state, saved = self.store.toggle_album({
            "id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk", "year": 2001, "trackCount": 14,
        })
        self.assertTrue(saved)
        self.assertEqual(state["savedAlbums"][0]["title"], "Discovery")
        self.assertEqual(state["savedAlbums"][0]["type"], "album")
        state, saved = self.store.toggle_album({"id": "MPREb_1", "title": "Discovery"})
        self.assertFalse(saved)
        self.assertEqual(state["savedAlbums"], [])
        with self.assertRaises(ValueError):
            self.store.toggle_album({"id": "x"})

        state, saved = self.store.toggle_artist({"id": "UC1", "name": "Björk", "thumbnail": "http://x/1.jpg"})
        self.assertTrue(saved)
        self.assertEqual(state["savedArtists"][0]["name"], "Björk")
        self.assertEqual(state["savedArtists"][0]["title"], "Björk")
        state, saved = self.store.toggle_artist({"id": "UC1", "title": "Björk"})
        self.assertFalse(saved)
        with self.assertRaises(ValueError):
            self.store.toggle_artist({"id": "UC1"})

    def test_recent_plays_dedupe_and_cap(self) -> None:
        self.store.add_recent(make_track(2))
        self.store.add_recent(make_track(1), {"type": "album", "id": "MPREb_album", "title": "Album"})
        recent = self.store.snapshot()["recent"]
        self.assertEqual([t["id"] for t in recent], ["vid1", "vid2"])
        self.assertEqual(recent[0]["context"], {"type": "album", "id": "MPREb_album", "title": "Album"})
        self.assertIn("playedAt", recent[0])
        # Playing the same song again moves it to the top and replaces its context.
        self.store.add_recent(make_track(1))
        recent = self.store.snapshot()["recent"]
        self.assertEqual([t["id"] for t in recent], ["vid1", "vid2"])
        self.assertNotIn("context", recent[0])
        for n in range(60):
            self.store.add_recent(make_track(100 + n))
        self.assertEqual(len(self.store.snapshot()["recent"]), 50)

    def test_recent_searches_dedupe_case_insensitively_and_clear(self) -> None:
        for query in ("daft punk", "  Björk  ", "daft   punk", "miles davis"):
            self.store.add_recent_search(query)
        self.assertEqual(self.store.snapshot()["recentSearches"], ["miles davis", "daft punk", "Björk"])
        self.assertEqual(self.store.add_recent_search("   "), ["miles davis", "daft punk", "Björk"])
        for n in range(15):
            self.store.add_recent_search(f"query {n}")
        self.assertEqual(len(self.store.snapshot()["recentSearches"]), 10)
        self.store.clear_recent_searches()
        self.assertEqual(self.store.snapshot()["recentSearches"], [])

    def test_save_player_sanitizes_input(self) -> None:
        saved = self.store.save_player({
            "tracks": [make_track(1), {"bad": True}, make_track(2)],
            "index": 5,
            "order": [0, 1, "2", 99],
            "shuffle": "yes",
            "repeat": "all",
            "source": {"type": "album", "id": "a", "title": "Album", "extra": "dropped"},
            "position": 999999999,
            "volume": 4,
        })
        self.assertEqual([t["id"] for t in saved["tracks"]], ["vid1", "vid2"])
        self.assertEqual(saved["index"], -1)  # 5 is out of range for two tracks
        self.assertEqual(saved["order"], [0, 1])
        self.assertFalse(saved["shuffle"])
        self.assertEqual(saved["repeat"], "all")
        self.assertEqual(saved["source"], {"type": "album", "id": "a", "title": "Album"})
        self.assertEqual(saved["position"], 24 * 3600.0)
        self.assertEqual(saved["volume"], 1.0)
        self.assertEqual(self.store.get_player(), saved)
        with self.assertRaises(ValueError):
            self.store.save_player([])

    def test_corrupt_file_is_moved_aside(self) -> None:
        self.path.write_text("{ not json", encoding="utf-8")
        store = LibraryStore(self.path)
        self.assertEqual(store.snapshot(), default_state())
        self.assertTrue(self.path.with_suffix(".corrupt.json").exists())
        self.assertFalse(self.path.exists())

    def test_search_library_ranks_across_sections(self) -> None:
        self.store.toggle_like(make_track(1) | {"title": "Harder, Better, Faster, Stronger", "artist": "Daft Punk", "artists": [{"name": "Daft Punk", "id": "UCdaft"}]})
        self.store.toggle_like(make_track(2) | {"title": "Aerodynamic"})
        self.store.create_playlist("Daft Punk Mix", "", make_track(1))
        self.store.toggle_album({"id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk"})
        self.store.toggle_artist({"id": "UC1", "name": "Daft Punk"})
        self.store.add_recent(make_track(3) | {"title": "One More Time", "artist": "Daft Punk", "artists": [{"name": "Daft Punk", "id": "UCdaft"}]})

        results = self.store.search_library("daft")
        self.assertEqual(len(results["playlists"]), 1)
        self.assertEqual(len(results["albums"]), 1)
        self.assertEqual(len(results["artists"]), 1)
        self.assertEqual({t["title"] for t in results["tracks"]}, {"Harder, Better, Faster, Stronger", "One More Time"})

        results = self.store.search_library("aerodynamic")
        self.assertEqual([t["title"] for t in results["tracks"]], ["Aerodynamic"])
        self.assertEqual(results["albums"], [])

        everything = self.store.search_library("  ")
        self.assertEqual(len(everything["tracks"]), 2)
        self.assertEqual(len(everything["playlists"]), 2)
        self.assertIn("disliked-songs", [p["id"] for p in everything["playlists"]])


if __name__ == "__main__":
    unittest.main()
