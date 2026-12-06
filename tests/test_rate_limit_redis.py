"""The same limit through the Redis backend (fakeredis stands in for the server)."""
from __future__ import annotations

import datetime as dt

import fakeredis
import pytest

from app.podcast.ratelimit import RedisRateLimiter, _window_for
from app.podcast.requestlog import ip_scope_hash
from conftest import DEFAULT_SALT


@pytest.fixture
def redis_client():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.flushall()


def test_redis_backend_allows_exactly_the_configured_budget(redis_client):
    limiter = RedisRateLimiter(redis_client, limit=3)
    scope = ip_scope_hash("203.0.113.20", DEFAULT_SALT)
    decisions = [limiter.consume(scope) for _ in range(3)]
    assert [d.allowed for d in decisions] == [True, True, True]
    assert decisions[-1].remaining == 0
    assert limiter.consume(scope).allowed is False


def test_redis_counter_key_expires(redis_client):
    limiter = RedisRateLimiter(redis_client, limit=5)
    scope = ip_scope_hash("203.0.113.21", DEFAULT_SALT)
    limiter.consume(scope)
    keys = [key for key in redis_client.keys("podcast:rl:*")]
    assert len(keys) == 1
    assert redis_client.ttl(keys[0]) > 0


def test_redis_keys_do_not_contain_the_client_address(redis_client):
    limiter = RedisRateLimiter(redis_client, limit=5)
    limiter.consume(ip_scope_hash("203.0.113.22", DEFAULT_SALT))
    keys = redis_client.keys("podcast:rl:*")
    assert all("203.0.113" not in key for key in keys)


def test_redis_window_switch_resets_the_counter(redis_client):
    limiter = RedisRateLimiter(redis_client, limit=1)
    scope = ip_scope_hash("203.0.113.23", DEFAULT_SALT)
    start = _window_for(dt.datetime.now(dt.timezone.utc), 60)
    assert limiter.consume(scope, now=start + dt.timedelta(seconds=1)).allowed is True
    assert limiter.consume(scope, now=start + dt.timedelta(seconds=2)).allowed is False
    nxt = start + dt.timedelta(seconds=61)
    assert limiter.consume(scope, now=nxt).allowed is True


def test_redis_peek_reports_the_current_hits(redis_client):
    limiter = RedisRateLimiter(redis_client, limit=10)
    scope = ip_scope_hash("203.0.113.24", DEFAULT_SALT)
    limiter.consume(scope)
    limiter.consume(scope)
    assert limiter.peek(scope) == 2


def test_app_accepts_an_injected_redis_backed_limiter(settings, episode_factory, redis_client):
    from fastapi.testclient import TestClient

    from app.main import create_app

    limiter = RedisRateLimiter(redis_client, limit=1)
    application = create_app(settings, rate_limiter=limiter)
    episode = episode_factory()
    try:
        with TestClient(application) as client:
            url = f"/podcast/audio/{episode['slug']}.mp3"
            assert client.get(url, headers={"X-Forwarded-For": "203.0.113.25"},
                              follow_redirects=False).status_code == 302
            assert client.get(url, headers={"X-Forwarded-For": "203.0.113.25"},
                              follow_redirects=False).status_code == 429
    finally:
        application.state.engine.dispose()
