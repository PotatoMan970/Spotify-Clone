"""The playback queue as a pure reducer-style object.

This mirrors the queue rules Rustify keeps outside its UI:
- shuffle keeps the current song first and shuffles the rest,
- turning shuffle off returns to the natural album/playlist order,
- "next" and "previous" know about repeat and where the queue ends,
- manual "play next" goes right after the current song.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Iterable


@dataclass
class QueueState:
    tracks: list[dict[str, Any]] = field(default_factory=list)
    index: int = -1
    order: list[int] = field(default_factory=list)
    shuffle: bool = False
    repeat: str = "off"  # "off" | "all" | "one"
    source: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: Any) -> "QueueState":
        if not isinstance(data, dict):
            return cls()
        tracks = [t for t in data.get("tracks", []) if isinstance(t, dict)]
        n = len(tracks)
        index = _clamp_int(data.get("index", -1), -1, n - 1, -1)
        order = _valid_order(data.get("order"), n)
        if not order and n:
            order = list(range(n))
        if n and index >= 0 and index not in order:
            order.append(index)
        repeat = data.get("repeat") if data.get("repeat") in ("off", "all", "one") else "off"
        source = data.get("source") if isinstance(data.get("source"), dict) else None
        return cls(
            tracks=tracks,
            index=index if n else -1,
            order=order,
            shuffle=bool(data.get("shuffle", False)),
            repeat=repeat,
            source=source,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "tracks": self.tracks,
            "index": self.index,
            "order": self.order,
            "shuffle": self.shuffle,
            "repeat": self.repeat,
            "source": self.source,
        }

    @property
    def current(self) -> dict[str, Any] | None:
        if 0 <= self.index < len(self.tracks):
            return self.tracks[self.index]
        return None

    @property
    def upcoming(self) -> list[int]:
        """Queue indices that will play after the current song."""
        if not self.order or self.index not in self.order:
            return []
        pos = self.order.index(self.index)
        return self.order[pos + 1 :]

    def _rebuild_order(self, rng: random.Random) -> None:
        n = len(self.tracks)
        if self.index < 0 or self.index >= n or not self.shuffle:
            self.order = list(range(n))
            return
        rest = [i for i in range(n) if i != self.index]
        rng.shuffle(rest)
        self.order = [self.index, *rest]

    def set_queue(
        self,
        tracks: Iterable[dict[str, Any]],
        start_index: int = 0,
        *,
        shuffle: bool | None = None,
        source: dict[str, Any] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        items = [t for t in tracks if isinstance(t, dict)]
        self.tracks = items
        self.index = _clamp_int(start_index, 0, len(items) - 1, -1) if items else -1
        if shuffle is not None:
            self.shuffle = bool(shuffle)
        self.source = source
        self._rebuild_order(rng or random.Random())
        if len(self.order) > 1 and self.index >= 0:
            self.order.remove(self.index)
            self.order.insert(0, self.index)

    def toggle_shuffle(self, rng: random.Random | None = None) -> bool:
        self.shuffle = not self.shuffle
        self._rebuild_order(rng or random.Random())
        if self.shuffle and self.index in self.order:
            self.order.remove(self.index)
            self.order.insert(0, self.index)
        return self.shuffle

    def cycle_repeat(self) -> str:
        self.repeat = {"off": "all", "all": "one", "one": "off"}[self.repeat]
        return self.repeat

    def next_index(self, *, auto: bool = False) -> tuple[int | None, bool]:
        """Return (queue index or None, replay_current)."""
        if not self.tracks or self.index < 0:
            return None, False
        if auto and self.repeat == "one":
            return self.index, True
        if self.index in self.order:
            pos = self.order.index(self.index)
            if pos + 1 < len(self.order):
                return self.order[pos + 1], False
        if self.repeat == "all" and self.order:
            return self.order[0], False
        return None, False

    def advance(self, *, auto: bool = False) -> tuple[int | None, bool]:
        target, replay = self.next_index(auto=auto)
        if target is not None and not replay:
            self.index = target
        return target, replay

    def previous_index(self, position_seconds: float = 0.0) -> int | None:
        if not self.tracks or self.index < 0:
            return None
        if position_seconds > 3 and self.index in self.order:
            return self.index
        if self.index in self.order:
            pos = self.order.index(self.index)
            if pos > 0:
                return self.order[pos - 1]
        if self.repeat == "all" and self.order:
            return self.order[-1]
        return self.index

    def jump_to(self, queue_index: int) -> bool:
        if 0 <= queue_index < len(self.tracks):
            self.index = queue_index
            if queue_index not in self.order:
                self.order.append(queue_index)
            return True
        return False

    def add(self, tracks: Iterable[dict[str, Any]], *, next_up: bool = False) -> list[int]:
        """Append tracks, or place them just after the current song."""
        added: list[int] = []
        for track in tracks:
            if not isinstance(track, dict):
                continue
            new_index = len(self.tracks)
            self.tracks.append(track)
            added.append(new_index)
            if self.index < 0:
                self.index = new_index
                self.order = [new_index]
            elif next_up and self.index in self.order:
                insert_at = self.order.index(self.index) + 1
                for offset, item in enumerate(added):
                    self.order.insert(insert_at + offset, item)
            else:
                self.order.append(new_index)
        return added

    def remove_at(self, queue_index: int) -> bool:
        if not (0 <= queue_index < len(self.tracks)):
            return False
        self.tracks.pop(queue_index)
        new_order: list[int] = []
        new_index = self.index
        for old in self.order:
            if old == queue_index:
                continue
            mapped = old - 1 if old > queue_index else old
            new_order.append(mapped)
            if old == self.index:
                new_index = mapped
        self.order = new_order
        if queue_index == self.index:
            # The current song was removed. Play the next song in the play order:
            # in shuffle that is the first remaining entry of the shuffled order,
            # otherwise it is the song that took the removed slot.
            if self.tracks:
                if self.shuffle and new_order:
                    new_index = new_order[0]
                elif new_index >= len(self.tracks):
                    new_index = len(self.tracks) - 1
                self.index = new_index
        elif queue_index < self.index:
            self.index -= 1
        elif self.index not in self.order and self.index >= 0:
            self.order.append(self.index)
        if not self.tracks:
            self.index = -1
            self.order = []
        return True

    def move(self, from_pos: int, to_pos: int) -> bool:
        """Reorder upcoming songs in the visible order. Current stays put."""
        if self.shuffle:
            return False
        n = len(self.tracks)
        if not (0 <= from_pos < n and 0 <= to_pos < n) or from_pos == to_pos:
            return False
        if from_pos == self.index or to_pos == self.index:
            return False  # the current song stays where it is
        current = self.tracks[self.index]
        track = self.tracks.pop(from_pos)
        self.tracks.insert(to_pos, track)
        self.index = next(i for i, item in enumerate(self.tracks) if item is current)
        self.order = list(range(n))
        return True


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < low or number > high:
        return default
    return number


def _valid_order(value: Any, count: int) -> list[int]:
    if not isinstance(value, list) or not count:
        return []
    seen: set[int] = set()
    order: list[int] = []
    for raw in value:
        try:
            number = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= number < count and number not in seen:
            seen.add(number)
            order.append(number)
    return order
