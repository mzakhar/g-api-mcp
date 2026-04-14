"""Advisory rate limiter for Gmail and Calendar API quota tracking.

Does NOT block or sleep — returns warnings so Claude can decide whether to proceed.
Gmail: ~250 quota units/second (most read ops = 5 units, list = 5, modify = 5, send = 100)
Calendar: 500 requests/100s per user
"""

import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class _Window:
    max_units: int
    window_seconds: float
    timestamps: deque = field(default_factory=deque)
    units: deque = field(default_factory=deque)

    def record(self, cost: int) -> tuple[bool, float]:
        """
        Record a request and return (within_limit, current_usage_fraction).
        """
        now = time.monotonic()
        cutoff = now - self.window_seconds

        # Evict stale entries
        while self.timestamps and self.timestamps[0] < cutoff:
            self.timestamps.popleft()
            self.units.popleft()

        current = sum(self.units)
        self.timestamps.append(now)
        self.units.append(cost)

        return (current + cost) <= self.max_units, (current + cost) / self.max_units


class RateLimiter:
    """
    Tracks API usage across a rolling time window.

    Usage:
        limiter = RateLimiter()
        ok, fraction = limiter.gmail(cost=5)
        if not ok:
            return {"warning": f"Approaching Gmail quota ({fraction:.0%} used)"}
    """

    def __init__(self) -> None:
        # Gmail: 250 units/second (rolling)
        self._gmail_window = _Window(max_units=250, window_seconds=1.0)
        # Gmail daily: 1,000,000,000 units/day — not tracked (impractical)
        # Calendar: 500 requests/100 seconds
        self._calendar_window = _Window(max_units=500, window_seconds=100.0)

    def gmail(self, cost: int = 5) -> tuple[bool, float]:
        """Record a Gmail API call. Returns (within_limit, usage_fraction)."""
        return self._gmail_window.record(cost)

    def calendar(self, cost: int = 1) -> tuple[bool, float]:
        """Record a Calendar API call. Returns (within_limit, usage_fraction)."""
        return self._calendar_window.record(cost)

    def gmail_warning(self, cost: int = 5) -> str | None:
        """Return a warning string if quota is getting tight, else None."""
        ok, fraction = self.gmail(cost)
        if not ok:
            return f"Gmail API quota exceeded in current window ({fraction:.0%} used). Consider slowing down."
        if fraction > 0.8:
            return f"Gmail API quota is {fraction:.0%} used in current second."
        return None

    def calendar_warning(self, cost: int = 1) -> str | None:
        """Return a warning string if Calendar quota is getting tight, else None."""
        ok, fraction = self.calendar(cost)
        if not ok:
            return f"Calendar API quota exceeded ({fraction:.0%} used in 100s window)."
        if fraction > 0.8:
            return f"Calendar API quota is {fraction:.0%} used."
        return None


# Module-level singleton
_limiter = RateLimiter()


def gmail(cost: int = 5) -> str | None:
    """Check Gmail quota. Returns warning string or None."""
    return _limiter.gmail_warning(cost)


def calendar(cost: int = 1) -> str | None:
    """Check Calendar quota. Returns warning string or None."""
    return _limiter.calendar_warning(cost)
