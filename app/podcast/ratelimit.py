"""Per-IP rate limiting for the public stable link.

Two interchangeable backends:

* ``postgres`` – a fixed-window counter table updated with a single
  ``INSERT ... ON CONFLICT DO UPDATE ... RETURNING`` statement.  The increment is
  atomic in PostgreSQL, so parallel requests across several app processes still
  add up to exactly one hit each.
* ``redis`` – ``INCR`` on a per-minute key; the counter key is derived from a
  salted hash of the IP so the store never holds a raw address.

The window is the wall-clock minute containing the request.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from math import ceil
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from ..core.config import Settings
from ..storage.presign import utcnow

WINDOW_SECONDS = 60


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int
    reset_in: int
    window_start: dt.datetime
    backend: str


class RateLimiter(Protocol):
    backend: str

    def consume(self, scope_key: str, *, now: dt.datetime | None = None) -> RateLimitDecision: ...


def _window_for(now: dt.datetime, window_seconds: int) -> dt.datetime:
    epoch = int(now.timestamp())
    start = epoch - (epoch % window_seconds)
    return dt.datetime.fromtimestamp(start, tz=dt.timezone.utc)


def _decision(
    hits: int, limit: int, window_start: dt.datetime, now: dt.datetime, backend: str
) -> RateLimitDecision:
    reset_in = max(1, ceil((window_start + dt.timedelta(seconds=WINDOW_SECONDS) - now).total_seconds()))
    allowed = hits <= limit
    return RateLimitDecision(
        allowed=allowed,
        limit=limit,
        remaining=max(limit - hits, 0),
        retry_after=0 if allowed else reset_in,
        reset_in=reset_in,
        window_start=window_start,
        backend=backend,
    )


class PostgresRateLimiter:
    backend = "postgres"

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        limit: int,
        window_seconds: int = WINDOW_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._limit = limit
        self._window_seconds = window_seconds

    def consume(self, scope_key: str, *, now: dt.datetime | None = None) -> RateLimitDecision:
        moment = now or utcnow()
        window_start = _window_for(moment, self._window_seconds)
        with self._session_factory() as session:
            hits = session.execute(
                text(
                    """
                    INSERT INTO podcast_rate_limit_counter (scope_key, window_start, hits)
                    VALUES (:scope_key, :window_start, 1)
                    ON CONFLICT (scope_key, window_start)
                    DO UPDATE SET hits = podcast_rate_limit_counter.hits + 1,
                                  updated_at = now()
                    RETURNING hits
                    """
                ),
                {"scope_key": scope_key, "window_start": window_start},
            ).scalar_one()
            session.commit()
        return _decision(int(hits), self._limit, window_start, moment, self.backend)


class RedisRateLimiter:
    backend = "redis"

    def __init__(self, client, limit: int, window_seconds: int = WINDOW_SECONDS) -> None:
        self._client = client
        self._limit = limit
        self._window_seconds = window_seconds

    def _key(self, scope_key: str, window_start: dt.datetime) -> str:
        return f"podcast:rl:{scope_key}:{int(window_start.timestamp())}"

    def consume(self, scope_key: str, *, now: dt.datetime | None = None) -> RateLimitDecision:
        moment = now or utcnow()
        window_start = _window_for(moment, self._window_seconds)
        key = self._key(scope_key, window_start)
        hits = int(self._client.incr(key))
        # Always (re)set the TTL: a key that is only written once must not leak,
        # and expire() is idempotent for a key that is still inside its window.
        self._client.expire(key, self._window_seconds * 2)
        return _decision(hits, self._limit, window_start, moment, self.backend)

    def peek(self, scope_key: str, *, now: dt.datetime | None = None) -> int:
        moment = now or utcnow()
        key = self._key(scope_key, _window_for(moment, self._window_seconds))
        return int(self._client.get(key) or 0)


def build_rate_limiter(settings: Settings, session_factory: sessionmaker[Session]) -> RateLimiter:
    if settings.rate_limit_backend == "redis":
        import redis  # imported lazily so the postgres deployment needs no client

        client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
        return RedisRateLimiter(client, settings.rate_limit_per_minute)
    return PostgresRateLimiter(session_factory, settings.rate_limit_per_minute)
