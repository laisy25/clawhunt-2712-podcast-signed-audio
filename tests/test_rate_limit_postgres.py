"""The 60 requests/minute per-IP limit, backed by the PostgreSQL counter."""
from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from app.podcast.ratelimit import PostgresRateLimiter, _window_for
from conftest import DEFAULT_SALT
from app.podcast.requestlog import ip_scope_hash

STABLE = "/podcast/audio/{}"


def _ip(value: str) -> dict[str, str]:
    return {"X-Forwarded-For": value}


def test_sixty_requests_succeed_and_the_sixty_first_is_429(client, episode_factory, frozen_time):
    episode = episode_factory()
    url = STABLE.format(f"{episode['slug']}.mp3")
    statuses = [
        client.get(url, headers=_ip("203.0.113.10"), follow_redirects=False).status_code
        for _ in range(60)
    ]
    assert statuses == [302] * 60
    blocked = client.get(url, headers=_ip("203.0.113.10"), follow_redirects=False)
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "rate_limited"


def test_429_carries_retry_after_and_rate_limit_headers(client, episode_factory, frozen_time):
    episode = episode_factory()
    url = STABLE.format(f"{episode['slug']}.mp3")
    for _ in range(60):
        client.get(url, headers=_ip("203.0.113.11"), follow_redirects=False)
    blocked = client.get(url, headers=_ip("203.0.113.11"), follow_redirects=False)
    assert blocked.status_code == 429
    assert blocked.headers["x-ratelimit-limit"] == "60"
    assert blocked.headers["x-ratelimit-remaining"] == "0"
    retry_after = int(blocked.headers["retry-after"])
    assert 1 <= retry_after <= 60
    assert blocked.headers["x-ratelimit-reset"] == str(retry_after)


def test_success_responses_expose_the_remaining_budget(client, episode_factory, frozen_time):
    episode = episode_factory()
    url = STABLE.format(f"{episode['slug']}.mp3")
    first = client.get(url, headers=_ip("203.0.113.12"), follow_redirects=False)
    second = client.get(url, headers=_ip("203.0.113.12"), follow_redirects=False)
    assert first.headers["x-ratelimit-remaining"] == "59"
    assert second.headers["x-ratelimit-remaining"] == "58"


def test_a_different_ip_has_its_own_bucket(client, episode_factory, frozen_time):
    episode = episode_factory()
    url = STABLE.format(f"{episode['slug']}.mp3")
    for _ in range(60):
        client.get(url, headers=_ip("203.0.113.13"), follow_redirects=False)
    assert client.get(url, headers=_ip("203.0.113.13"), follow_redirects=False).status_code == 429
    assert client.get(url, headers=_ip("203.0.113.14"), follow_redirects=False).status_code == 302


def test_404_responses_also_consume_the_budget(client, episode_factory, frozen_time):
    url = STABLE.format("missing-episode.mp3")
    for _ in range(60):
        assert client.get(url, headers=_ip("203.0.113.15"), follow_redirects=False).status_code == 404
    assert client.get(url, headers=_ip("203.0.113.15"), follow_redirects=False).status_code == 429


def test_window_rolls_over_after_a_minute(app, engine):
    limiter = PostgresRateLimiter(app.state.session_factory, limit=2, window_seconds=60)
    scope = ip_scope_hash("198.51.100.7", DEFAULT_SALT)
    window_start = _window_for(dt.datetime.now(dt.timezone.utc), 60)
    first = window_start + dt.timedelta(seconds=5)
    assert limiter.consume(scope, now=first).allowed is True
    assert limiter.consume(scope, now=first + dt.timedelta(seconds=1)).allowed is True
    blocked = limiter.consume(scope, now=first + dt.timedelta(seconds=2))
    assert blocked.allowed is False
    assert blocked.retry_after >= 1
    later = first + dt.timedelta(seconds=61)
    assert limiter.consume(scope, now=later).allowed is True
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT hits FROM podcast_rate_limit_counter ORDER BY window_start")
        ).scalars().all()
    assert rows == [3, 1]


def test_counter_increment_is_atomic_under_concurrency(app):
    limiter = PostgresRateLimiter(app.state.session_factory, limit=60, window_seconds=60)
    scope = ip_scope_hash("198.51.100.8", DEFAULT_SALT)
    now = _window_for(dt.datetime.now(dt.timezone.utc), 60) + dt.timedelta(seconds=10)

    def call(_index: int) -> bool:
        return limiter.consume(scope, now=now).allowed

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(call, range(70)))
    assert sum(results) == 60


@pytest.mark.parametrize("raw_ip", ["198.51.100.9", "2001:db8:abcd::1"])
def test_scope_key_never_contains_the_raw_address(raw_ip):
    digest = ip_scope_hash(raw_ip, DEFAULT_SALT)
    assert raw_ip not in digest
    assert len(digest) == 32
