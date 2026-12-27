"""Bounded, process-local sliding-window rate limiting for authenticated API principals."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from typing import Any


def rate_limit_settings() -> dict[str, int]:
    """Read validated limits; expensive model/ingestion operations get a tighter budget."""
    try:
        general = int(os.getenv("KNOWLEDGEOPS_RATE_LIMIT_PER_MINUTE", "120"))
        expensive = int(os.getenv("KNOWLEDGEOPS_EXPENSIVE_RATE_LIMIT_PER_MINUTE", "10"))
        window = int(os.getenv("KNOWLEDGEOPS_RATE_LIMIT_WINDOW_SECONDS", "60"))
    except ValueError as exc:
        raise RuntimeError("Rate-limit settings must be positive integers.") from exc
    if min(general, expensive, window) < 1:
        raise RuntimeError("Rate-limit settings must be positive integers.")
    return {
        "general_limit": general,
        "expensive_limit": expensive,
        "window_seconds": window,
    }


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window limiter with a hard cap on in-memory buckets.

    State is local to one Python process. Multi-worker and multi-instance deployments
    must use a shared limiter (for example Redis) before relying on global quotas.
    """

    def __init__(self, max_buckets: int = 10000) -> None:
        self.max_buckets = max_buckets
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Clear counters; intended for deterministic tests and local administration."""
        with self._lock:
            self._events.clear()

    def check(
        self,
        key: str,
        limit: int,
        window_seconds: int,
        now: float | None = None,
    ) -> dict[str, Any]:
        if limit < 1 or window_seconds < 1:
            raise ValueError("limit and window_seconds must be positive.")
        current = time.monotonic() if now is None else now
        cutoff = current - window_seconds
        with self._lock:
            events = self._events.get(key)
            if events is None:
                if len(self._events) >= self.max_buckets:
                    self._events.pop(next(iter(self._events)))
                events = deque()
                self._events[key] = events

            while events and events[0] <= cutoff:
                events.popleft()

            if len(events) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (current - events[0])))
                return {
                    "allowed": False,
                    "remaining": 0,
                    "retry_after": retry_after,
                    "reset_after": retry_after,
                }

            events.append(current)
            reset_after = max(1, math.ceil(window_seconds - (current - events[0])))
            return {
                "allowed": True,
                "remaining": max(0, limit - len(events)),
                "retry_after": 0,
                "reset_after": reset_after,
            }
