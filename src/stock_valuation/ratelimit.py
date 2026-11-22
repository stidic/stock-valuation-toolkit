"""Client-side request pacing.

SEC fair-access guidance caps automated traffic at 10 requests per second per
client. The limiter below spaces requests by a fixed minimum interval, which is
stricter than a sliding window (it never bursts) and trivially correct.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

SEC_MAX_REQUESTS_PER_SECOND = 10.0
DEFAULT_REQUESTS_PER_SECOND = 8.0


class RateLimiter:
    """Block so that consecutive ``wait`` calls are at least ``1 / rate`` seconds apart."""

    def __init__(
        self,
        requests_per_second: float = DEFAULT_REQUESTS_PER_SECOND,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        if requests_per_second > SEC_MAX_REQUESTS_PER_SECOND:
            raise ValueError(
                f"requests_per_second may not exceed the SEC limit of "
                f"{SEC_MAX_REQUESTS_PER_SECOND:g}"
            )
        self.min_interval = 1.0 / requests_per_second
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_allowed: float | None = None

    def wait(self) -> float:
        """Sleep if needed, reserve the next slot, and return the seconds slept."""
        with self._lock:
            now = self._clock()
            delay = 0.0
            if self._next_allowed is not None and now < self._next_allowed:
                delay = self._next_allowed - now
                self._sleep(delay)
                now = self._next_allowed
            self._next_allowed = now + self.min_interval
            return delay
