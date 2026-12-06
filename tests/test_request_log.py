"""Stable-link request logging and IP masking."""
from __future__ import annotations

import datetime as dt
import pytest

from app.podcast.requestlog import (
    MAX_USER_AGENT,
    RequestLogWriter,
    anonymize_ip,
    client_ip,
    ip_scope_hash,
)
from conftest import DEFAULT_SALT

STABLE = "/podcast/audio/{}"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("203.0.113.45", "203.0.113.0/24"),
        ("10.1.2.3", "10.1.2.0/24"),
        ("2001:db8:abcd:12::5", "2001:db8:abcd::/48"),
        ("[2001:db8:abcd::1]", "2001:db8:abcd::/48"),
        ("fe80::1%eth0", "fe80::/48"),
        ("", "unknown"),
        ("not-an-ip", "unknown"),
        (None, "unknown"),
    ],
)
def test_anonymise_ip_keeps_only_three_segments(raw, expected):
    assert anonymize_ip(raw) == expected


def test_client_ip_uses_the_first_forwarded_hop():
    headers = {"x-forwarded-for": "203.0.113.45, 10.0.0.1, 10.0.0.2"}
    assert client_ip(headers, "127.0.0.1", trust_proxy=True) == "203.0.113.45"


def test_client_ip_ignores_forwarded_header_without_a_trusted_proxy():
    headers = {"x-forwarded-for": "203.0.113.45"}
    assert client_ip(headers, "127.0.0.1", trust_proxy=False) == "127.0.0.1"


def test_client_ip_falls_back_to_the_peer_behind_a_proxy():
    assert client_ip({}, "127.0.0.1", trust_proxy=True) == "127.0.0.1"


def test_redirect_writes_one_log_row(client, episode_factory, log_rows):
    episode = episode_factory()
    response = client.get(
        STABLE.format(f"{episode['slug']}.mp3"),
        follow_redirects=False,
        headers={"X-Forwarded-For": "203.0.113.45", "User-Agent": "Overcast/3.0"},
    )
    assert response.status_code == 302
    rows = log_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["slug"] == episode["slug"]
    assert row["status_code"] == 302
    assert row["ip_masked"] == "203.0.113.0/24"
    assert row["user_agent"] == "Overcast/3.0"
    assert row["episode_id"] == episode["id"]
    assert row["requested_at"] is not None


def test_full_client_address_is_never_stored(client, episode_factory, engine):
    episode = episode_factory()
    client.get(
        STABLE.format(f"{episode['slug']}.mp3"),
        headers={"X-Forwarded-For": "203.0.113.45"},
        follow_redirects=False,
    )
    from sqlalchemy import text

    with engine.connect() as connection:
        dump = " ".join(
            str(value)
            for row in connection.execute(text("SELECT * FROM podcast_request_log"))
            for value in row
        )
    assert "203.0.113.45" not in dump
    assert "203.0.113.0/24" in dump


def test_404_is_logged_with_the_requested_slug(client, log_rows):
    client.get(STABLE.format("ghost-episode.mp3"), headers={"X-Forwarded-For": "203.0.113.46"})
    rows = log_rows()
    assert len(rows) == 1
    assert rows[0]["slug"] == "ghost-episode"
    assert rows[0]["status_code"] == 404


def test_rate_limited_requests_are_not_logged(client, episode_factory, log_rows, frozen_time):
    episode = episode_factory()
    url = STABLE.format(f"{episode['slug']}.mp3")
    for _ in range(61):
        client.get(url, headers={"X-Forwarded-For": "203.0.113.47"}, follow_redirects=False)
    assert len(log_rows()) == 60


def test_user_agent_is_truncated(client, episode_factory, log_rows):
    episode = episode_factory()
    long_agent = "Agent/" + "x" * 900
    client.get(
        STABLE.format(f"{episode['slug']}.mp3"),
        headers={"User-Agent": long_agent, "X-Forwarded-For": "203.0.113.48"},
        follow_redirects=False,
    )
    row = log_rows()[0]
    assert len(row["user_agent"]) == MAX_USER_AGENT


def test_logging_can_be_disabled(episode_factory, log_rows, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.config import Settings
    from app.main import create_app

    monkeypatch.setenv("PODCAST_REQUEST_LOG_ENABLED", "false")
    application = create_app(Settings.from_env())
    episode = episode_factory()
    try:
        with TestClient(application) as disabled_client:
            assert disabled_client.get(
                STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False
            ).status_code == 302
    finally:
        application.state.engine.dispose()
    assert log_rows() == []


def test_log_write_failure_does_not_break_the_redirect(settings, episode_factory):
    from fastapi.testclient import TestClient

    from app.main import create_app

    class ExplodingFactory:
        def __call__(self, *args, **kwargs):
            raise RuntimeError("database is on fire")

    application = create_app(settings, request_logger=RequestLogWriter(ExplodingFactory()))
    episode = episode_factory()
    try:
        with TestClient(application) as failing_client:
            response = failing_client.get(
                STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False
            )
            assert response.status_code == 302
    finally:
        application.state.engine.dispose()


def test_writer_returns_false_instead_of_raising():
    class ExplodingFactory:
        def __call__(self, *args, **kwargs):
            raise RuntimeError("nope")

    writer = RequestLogWriter(ExplodingFactory())
    assert writer.record(slug="x", status_code=302, ip_masked="0.0.0.0/0") is False


def test_writer_stores_masked_ip_and_episode_reference(session_factory, engine, episode_factory):
    writer = RequestLogWriter(session_factory)
    episode_id = episode_factory()["id"]
    assert writer.record(
        slug="episode-9",
        status_code=302,
        ip_masked=anonymize_ip("198.51.100.33"),
        user_agent="curl/8",
        episode_id=episode_id,
        duration_ms=3,
    )
    from sqlalchemy import text

    with engine.connect() as connection:
        row = connection.execute(text("SELECT * FROM podcast_request_log")).mappings().one()
    assert row["slug"] == "episode-9"
    assert row["ip_masked"] == "198.51.100.0/24"
    assert row["episode_id"] == episode_id
    assert row["duration_ms"] == 3
    assert row["requested_at"] is not None


def test_scope_hash_is_salted():
    assert ip_scope_hash("203.0.113.45", DEFAULT_SALT) != ip_scope_hash(
        "203.0.113.45", DEFAULT_SALT + "x"
    )
