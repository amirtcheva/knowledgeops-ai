"""Sliding-window rate limiting with process-local and shared Redis backends."""
from __future__ import annotations

import hashlib
import math
import os
import threading
import time
import uuid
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

    State is local to one Python process. Use Redis for shared quotas across workers
    or application instances.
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

    async def async_check(
        self, key: str, limit: int, window_seconds: int
    ) -> dict[str, Any]:
        """Async adapter used by the API middleware."""
        return self.check(key, limit, window_seconds)

    async def async_healthcheck(self) -> bool:
        """In-memory limiter is ready whenever the process is running."""
        return True

    async def close(self) -> None:
        """Match the Redis backend lifecycle; no resources need closing."""


_REDIS_SLIDING_WINDOW_SCRIPT = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local clock = redis.call('TIME')
local now_ms = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)

redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', key)

if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_after = math.max(1, math.ceil((tonumber(oldest[2]) + window_ms - now_ms) / 1000))
    return {0, 0, retry_after, retry_after}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
count = count + 1

local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local reset_after = math.max(1, math.ceil((tonumber(oldest[2]) + window_ms - now_ms) / 1000))
return {1, math.max(0, limit - count), 0, reset_after}
"""


class RedisSlidingWindowRateLimiter:
    """Atomic Redis-backed sliding-window limiter shared across workers and instances."""

    def __init__(self, redis_url: str, key_prefix: str = "knowledgeops:rate-limit") -> None:
        if not redis_url:
            raise ValueError("A Redis URL is required for the Redis rate limiter.")
        from redis.asyncio import Redis

        self._client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            health_check_interval=30,
        )
        self._script = self._client.register_script(_REDIS_SLIDING_WINDOW_SCRIPT)
        self._key_prefix = key_prefix

    async def async_check(
        self, key: str, limit: int, window_seconds: int
    ) -> dict[str, Any]:
        if limit < 1 or window_seconds < 1:
            raise ValueError("limit and window_seconds must be positive.")
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        try:
            result = await self._script(
                keys=[f"{self._key_prefix}:{digest}"],
                args=[window_seconds * 1000, limit, uuid.uuid4().hex],
            )
        except Exception as exc:
            raise RuntimeError("The shared Redis rate limiter is unavailable.") from exc
        return {
            "allowed": bool(int(result[0])),
            "remaining": int(result[1]),
            "retry_after": int(result[2]),
            "reset_after": int(result[3]),
        }

    async def async_healthcheck(self) -> bool:
        """Check the shared Redis dependency without consuming a rate-limit token."""
        try:
            return bool(await self._client.ping())
        except Exception:
            return False

    async def close(self) -> None:
        await self._client.aclose()


def create_rate_limiter():
    """Build the configured limiter; Redis is opt-in and fails closed when unavailable."""
    backend = os.getenv("KNOWLEDGEOPS_RATE_LIMIT_BACKEND", "memory").strip().lower()
    if backend == "memory":
        return SlidingWindowRateLimiter(max_buckets=10000)
    if backend == "redis":
        redis_url = os.getenv("KNOWLEDGEOPS_REDIS_URL", "").strip()
        if not redis_url:
            raise RuntimeError(
                "KNOWLEDGEOPS_REDIS_URL is required when "
                "KNOWLEDGEOPS_RATE_LIMIT_BACKEND=redis."
            )
        return RedisSlidingWindowRateLimiter(redis_url)
    raise RuntimeError("KNOWLEDGEOPS_RATE_LIMIT_BACKEND must be 'memory' or 'redis'.")
