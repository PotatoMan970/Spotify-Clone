from __future__ import annotations

import unittest

from musify import search


class SearchTests(unittest.TestCase):
    def test_fold_removes_accents_and_punctuation(self) -> None:
        self.assertEqual(search.fold("Björk"), "bjork")
        self.assertEqual(search.fold("  Daft   Punk & Friends! "), "daft punk and friends")
        self.assertEqual(search.fold("The Dark Side of the Moon"), "the dark side of the moon")
        self.assertEqual(search.fold(""), "")
        self.assertEqual(search.fold(None), "")

    def test_tokens(self) -> None:
        self.assertEqual(search.tokens("  Café—del  Mar "), ["cafe", "del", "mar"])
        self.assertEqual(search.tokens("   "), [])

    def test_rank_is_accent_folding_and_word_order_independent(self) -> None:
        items = [
            {"title": "The Dark Side of the Moon", "artist": "Pink Floyd"},
            {"title": "Moonlight", "artist": "Kali Uchis"},
            {"title": "Medúlla", "artist": "Björk"},
            {"title": "Homogenic", "artist": "Björk"},
        ]
        fields = lambda item: [item["title"], item["artist"]]
        hits = search.rank(items, "bjork homogenic", fields=fields)
        self.assertEqual([h["title"] for h in hits], ["Homogenic"])
        hits = search.rank(items, "moon dark side", fields=fields)
        self.assertEqual(hits[0]["title"], "The Dark Side of the Moon")
        # Every query token must be present.
        self.assertEqual(search.rank(items, "bjork moon", fields=fields), [])

    def test_rank_prefers_exact_and_title_matches_and_keeps_ties_in_order(self) -> None:
        items = [
            {"title": "Blue", "artist": "Joni Mitchell"},
            {"title": "Blue Train", "artist": "John Coltrane"},
            {"title": "Kind of Blue", "artist": "Miles Davis"},
            {"title": "Blue", "artist": "Other"},
        ]
        hits = search.rank(items, "blue", fields=lambda i: [i["title"], i["artist"]])
        self.assertEqual([h["artist"] for h in hits[:2]], ["Joni Mitchell", "Other"])
        self.assertEqual(hits[2]["title"], "Blue Train")
        self.assertEqual(hits[3]["title"], "Kind of Blue")

    def test_rank_empty_query_returns_everything_in_order(self) -> None:
        items = [{"title": "A"}, {"title": "B"}]
        self.assertEqual(search.rank(items, "   ", fields=lambda i: [i["title"]]), items)

    def test_rank_ignores_none_fields(self) -> None:
        items = [{"title": "Song", "album": None}]
        hits = search.rank(items, "song", fields=lambda i: [i["title"], i["album"]])
        self.assertEqual(len(hits), 1)

    def test_track_fields_and_entity_fields(self) -> None:
        track = {
            "title": "Around the World",
            "artist": "Daft Punk",
            "album": {"name": "Homework"},
            "artists": [{"name": "Daft Punk"}, {"name": "Guest"}],
        }
        values = search.track_fields(track)
        self.assertEqual(values, ["Around the World", "Daft Punk", "Homework", "Daft Punk", "Guest"])
        track["album"] = "Discovery"
        self.assertIn("Discovery", search.track_fields(track))
        entity = {"title": "Random Access Memories", "artist": "Daft Punk", "artists": [{"name": "Daft Punk"}]}
        self.assertIn("Random Access Memories", search.entity_fields(entity))
        self.assertEqual(
            search.track_fields({"title": "X", "artist": "", "artists": [None, "bad", {"name": "Y"}]}),
            ["X", "", "Y"],
        )


if __name__ == "__main__":
    unittest.main()
