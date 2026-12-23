from __future__ import annotations

import unittest

from musify.player import QueueState


def track(n: int) -> dict:
    return {"id": f"vid{n}", "title": f"Song {n}"}


def queue(n: int = 5) -> QueueState:
    state = QueueState()
    state.set_queue([track(i) for i in range(n)])
    return state


class QueueTests(unittest.TestCase):
    def test_round_trip_and_invalid_data(self) -> None:
        self.assertEqual(QueueState.from_dict(None).index, -1)
        self.assertEqual(QueueState.from_dict({"tracks": "nope"}).tracks, [])
        state = QueueState.from_dict({
            "tracks": [track(0), track(1)], "index": 9, "order": [5, 1, 1, "x"], "repeat": "sometimes", "shuffle": 1,
        })
        self.assertEqual(state.index, -1)  # an out-of-range index falls back to -1
        # A valid index is kept and added to the order when it is missing.
        state = QueueState.from_dict({"tracks": [track(0), track(1)], "index": 1, "order": [0]})
        self.assertEqual(state.index, 1)
        self.assertEqual(state.order, [0, 1])
        self.assertEqual(state.repeat, "off")
        self.assertEqual(state.to_dict()["tracks"], [track(0), track(1)])

    def test_next_previous_and_repeat(self) -> None:
        state = queue(3)
        self.assertEqual(state.next_index(), (1, False))
        self.assertEqual(state.previous_index(), 0)
        state.index = 0
        self.assertEqual(state.previous_index(), 0)
        state.index = 2
        self.assertEqual(state.next_index(), (None, False))
        state.cycle_repeat()
        self.assertEqual(state.repeat, "all")
        self.assertEqual(state.next_index(), (0, False))
        self.assertEqual(state.next_index(auto=True), (0, False))
        state.cycle_repeat()
        self.assertEqual(state.repeat, "one")
        self.assertEqual(state.next_index(auto=True), (2, True))
        self.assertEqual(state.previous_index(10.0), 2)
        state.cycle_repeat()
        self.assertEqual(state.repeat, "off")

    def test_advance_updates_index(self) -> None:
        state = queue(3)
        self.assertEqual(state.advance(), (1, False))
        self.assertEqual(state.index, 1)
        self.assertEqual(state.advance(), (2, False))
        self.assertEqual(state.advance(), (None, False))
        self.assertEqual(state.index, 2)

    def test_shuffle_keeps_current_first(self) -> None:
        state = queue(6)
        state.index = 3
        self.assertTrue(state.toggle_shuffle(rng=__import__("random").Random(7)))
        self.assertEqual(state.order[0], 3)
        self.assertEqual(sorted(state.order), list(range(6)))
        # Every other song plays before returning to the current one.
        seen = [state.index]
        for _ in range(5):
            nxt, replay = state.advance()
            self.assertFalse(replay)
            seen.append(nxt)
        self.assertEqual(sorted(seen), list(range(6)))
        self.assertEqual(state.next_index(), (None, False))
        self.assertFalse(state.toggle_shuffle())
        self.assertEqual(state.order, list(range(6)))

    def test_add_next_up_and_append(self) -> None:
        state = queue(3)
        state.index = 0
        added = state.add([track(9)], next_up=True)
        self.assertEqual(added, [3])
        self.assertEqual(state.order, [0, 3, 1, 2])
        state.add([track(10)])
        self.assertEqual(state.order, [0, 3, 1, 2, 4])
        empty = QueueState()
        empty.add([track(0)])
        self.assertEqual((empty.index, empty.order), (0, [0]))

    def test_remove_earlier_track_keeps_current(self) -> None:
        state = queue(4)
        state.index = 2
        self.assertTrue(state.remove_at(0))
        self.assertEqual(state.index, 1)
        self.assertEqual(state.current, track(2))
        self.assertEqual(state.order, [0, 1, 2])
        self.assertEqual(len(state.tracks), 3)

    def test_remove_current_natural_order_picks_next_slot(self) -> None:
        state = queue(4)
        state.index = 1
        state.remove_at(1)
        self.assertEqual(state.current, track(2))
        self.assertEqual(state.index, 1)
        self.assertEqual(state.order, [0, 1, 2])
        # Removing the last song falls back to the new last song.
        state.index = 2
        state.remove_at(2)
        self.assertEqual(state.current, track(2))

    def test_remove_current_in_shuffle_picks_first_remaining_in_play_order(self) -> None:
        state = queue(5)
        state.shuffle = True
        state.index = 2
        state.order = [2, 4, 0, 3, 1]
        self.assertTrue(state.remove_at(2))
        self.assertEqual(state.order, [3, 0, 2, 1])
        self.assertEqual(state.index, 3)  # the first remaining entry of the shuffled order
        self.assertEqual(state.current, track(4))
        self.assertIn(state.index, state.order)

    def test_remove_only_track_empties_queue(self) -> None:
        state = queue(1)
        state.remove_at(0)
        self.assertEqual((state.tracks, state.index, state.order), ([], -1, []))
        self.assertFalse(state.remove_at(0))
        self.assertIsNone(state.current)
        self.assertEqual(state.upcoming, [])

    def test_move_keeps_current_song_and_tracks_identity(self) -> None:
        state = queue(5)
        state.index = 2
        current = state.current
        self.assertFalse(state.move(2, 4))
        self.assertFalse(state.move(0, 2))
        self.assertFalse(state.move(1, 1))
        self.assertFalse(state.move(-1, 2))
        self.assertTrue(state.move(0, 3))
        self.assertIs(state.current, current)
        self.assertEqual(state.index, 1)
        self.assertEqual([t["id"] for t in state.tracks], ["vid1", "vid2", "vid3", "vid0", "vid4"])
        self.assertEqual(state.order, [0, 1, 2, 3, 4])
        state.shuffle = True
        self.assertFalse(state.move(0, 2))

    def test_jump_to(self) -> None:
        state = queue(3)
        self.assertTrue(state.jump_to(2))
        self.assertEqual(state.index, 2)
        self.assertIn(2, state.order)
        self.assertFalse(state.jump_to(7))

    def test_upcoming(self) -> None:
        state = queue(4)
        state.index = 1
        self.assertEqual(state.upcoming, [2, 3])
        state.index = 3
        self.assertEqual(state.upcoming, [])


if __name__ == "__main__":
    unittest.main()
