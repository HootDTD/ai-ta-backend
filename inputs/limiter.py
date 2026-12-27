from __future__ import annotations

import time
from collections import Counter, deque
from collections.abc import Callable
from threading import Lock


class SlidingWindow:
    """At most ``count`` admissions per key in any ``window_s`` seconds, in this process."""

    def __init__(
        self, count: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._count = count
        self._window_s = window_s
        self._clock = clock
        self._lock = Lock()
        self._log: deque[tuple[float, str]] = deque()
        self._counts: Counter[str] = Counter()

    def admit(self, key: str) -> bool:
        with self._lock:
            now = self._clock()
            while self._log and self._log[0][0] <= now - self._window_s:
                _, expired = self._log.popleft()
                self._counts[expired] -= 1
                if self._counts[expired] == 0:
                    del self._counts[expired]
            if self._counts[key] >= self._count:
                return False
            self._log.append((now, key))
            self._counts[key] += 1
            return True
