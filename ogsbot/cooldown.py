"""A per-user wait between actions, kept in memory."""

from __future__ import annotations

import time
from typing import Callable, Dict


class Cooldown:
    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.seconds = seconds
        self.clock = clock
        self._ready_at: Dict[int, float] = {}

    def try_start(self, key: int) -> float:
        """Start the wait and return 0, or return the seconds left if one is running."""
        now = self.clock()
        self._ready_at = {k: ready for k, ready in self._ready_at.items() if ready > now}
        if key in self._ready_at:
            return self._ready_at[key] - now
        self._ready_at[key] = now + self.seconds
        return 0

    def release(self, key: int) -> None:
        """End the wait early, for an action that didn't go through."""
        self._ready_at.pop(key, None)
