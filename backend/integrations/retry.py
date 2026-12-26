"""Rate limiting (token-bucket) and exponential backoff retry helpers."""

from __future__ import annotations

import random
import threading
import time
from collections import deque


class RollingWindowRateLimiter:
    """Thread-safe sliding-window rate limiter enforcing <= max_calls per window_seconds."""

    def __init__(self, max_calls: int = 25, window_seconds: float = 60.0) -> None:
        self.max_calls = max(1, max_calls)
        self.window_seconds = window_seconds
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """Block until a call slot is available. Returns total seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                now = time.monotonic()
                cutoff = now - self.window_seconds
                while self._timestamps and self._timestamps[0] <= cutoff:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.max_calls:
                    self._timestamps.append(now)
                    return waited
                sleep_for = self._timestamps[0] + self.window_seconds - now + 0.01
            time.sleep(max(0.01, sleep_for))
            waited += max(0.01, sleep_for)


def compute_backoff_seconds(
    attempt: int,
    base: float = 1.0,
    cap: float = 32.0,
    retry_after: str | None = None,
) -> float:
    """Compute full-jitter exponential backoff, respecting Retry-After header when present."""
    if retry_after:
        try:
            parsed = float(retry_after)
            if parsed > 0:
                return min(parsed, cap)
        except ValueError:
            pass
    exp = min(cap, base * (2 ** max(0, attempt - 1)))
    return random.uniform(0.1 * exp, exp)
