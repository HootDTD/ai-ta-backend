from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from inputs.limiter import SlidingWindow


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_room_returns_as_each_entry_leaves_the_window() -> None:
    clock = Clock()
    window = SlidingWindow(2, 10, clock)
    assert window.admit("a")
    clock.now = 6
    assert window.admit("a")
    assert not window.admit("a")
    assert window.admit("b")
    clock.now = 10
    assert window.admit("a")
    assert not window.admit("a")


def test_a_refusal_does_not_extend_the_wait() -> None:
    clock = Clock()
    window = SlidingWindow(1, 10, clock)
    assert window.admit("a")
    clock.now = 9
    assert not window.admit("a")
    clock.now = 10
    assert window.admit("a")


def test_a_key_is_forgotten_when_its_entries_expire() -> None:
    clock = Clock()
    window = SlidingWindow(1, 10, clock)
    window.admit("a")
    clock.now = 10
    window.admit("b")
    assert list(window._counts) == ["b"]


def test_threads_decide_one_at_a_time() -> None:
    inside: list[int] = []
    overlaps: list[int] = []

    def slow_clock() -> float:
        inside.append(1)
        time.sleep(0.005)
        overlaps.append(len(inside))
        inside.pop()
        return 0

    window = SlidingWindow(3, 10, slow_clock)
    with ThreadPoolExecutor(8) as pool:
        admitted = list(pool.map(lambda _: window.admit("a"), range(8)))
    assert sum(admitted) == 3
    assert overlaps == [1] * 8
