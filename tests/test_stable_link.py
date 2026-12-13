"""GET /podcast/audio/{slug}.{ext} - the public RSS enclosure URL."""
from __future__ import annotations

import datetime as dt
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.models import Episode

STABLE = "/podcast/audio/{}"


def _query(location: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(location).query)


def test_published_episode_redirects_to_a_fresh_signed_link(client, episode_factory):
    episode = episode_factory()
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    assert episode["audio_object_key"] in urlsplit(location).path
    assert _query(location)["X-Amz-Expires"] == ["600"]


def test_redirect_carries_the_episode_content_type(client, episode_factory):
    episode = episode_factory()
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert response.headers["content-type"] == "audio/mpeg"


def test_redirect_is_not_cacheable(client, episode_factory):
    episode = episode_factory()
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert response.headers["cache-control"] == "no-store"


def test_each_request_issues_a_link_expiring_ten_minutes_later(client, episode_factory):
    episode = episode_factory()
    before = dt.datetime.now(dt.timezone.utc)
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    issued = dt.datetime.strptime(
        _query(response.headers["location"])["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ"
    ).replace(tzinfo=dt.timezone.utc)
    assert issued >= before - dt.timedelta(seconds=5)
    assert issued <= before + dt.timedelta(seconds=5)


def test_offline_episode_returns_404_immediately(client, episode_factory, session_factory):
    episode = episode_factory()
    first = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert first.status_code == 302
    with session_factory() as session:
        row = session.get(Episode, episode["id"])
        row.status = "offline"
        session.commit()
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"


def test_deleted_episode_returns_404(client, episode_factory):
    episode = episode_factory(deleted_at=dt.datetime.now(dt.timezone.utc))
    assert client.get(STABLE.format(f"{episode['slug']}.mp3")).status_code == 404


def test_draft_episode_returns_404(client, episode_factory):
    episode = episode_factory(status="draft")
    assert client.get(STABLE.format(f"{episode['slug']}.mp3")).status_code == 404


def test_external_hosting_episode_returns_404(client, episode_factory):
    episode = episode_factory(hosting_mode="external", audio_object_key=None, audio_ext=None)
    assert client.get(STABLE.format(f"{episode['slug']}.m4a")).status_code == 404


def test_unknown_slug_returns_404(client):
    assert client.get(STABLE.format("no-such-episode.mp3")).status_code == 404


def test_extension_must_match_the_stored_audio(client, episode_factory):
    episode = episode_factory()
    assert client.get(STABLE.format(f"{episode['slug']}.m4a")).status_code == 404


def test_extension_comparison_is_case_insensitive(client, episode_factory):
    episode = episode_factory()
    response = client.get(STABLE.format(f"{episode['slug']}.MP3"), follow_redirects=False)
    assert response.status_code == 302


def test_filename_without_extension_returns_404(client, episode_factory):
    episode = episode_factory()
    assert client.get(STABLE.format(episode["slug"])).status_code == 404


def test_malformed_extension_returns_404(client):
    assert client.get("/podcast/audio/episode-001.too-long-extension").status_code == 404


def test_redirect_requires_no_cookie_or_token(client, episode_factory):
    episode = episode_factory()
    response = client.get(
        STABLE.format(f"{episode['slug']}.mp3"),
        follow_redirects=False,
        headers={"user-agent": "AppleCoreMedia/1.0.0 (iPhone; U; CPU OS 17_1)"},
    )
    assert response.status_code == 302


def test_opus_episode_reports_an_ogg_container(client, episode_factory):
    episode = episode_factory(
        slug="opus-episode", audio_ext="opus", audio_object_key="podcast/opus-episode.opus",
        content_type=None,
    )
    response = client.get(STABLE.format("opus-episode.opus"), follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["content-type"] == "audio/ogg"


def test_two_episodes_get_different_signatures(client, episode_factory):
    first = episode_factory()
    second = episode_factory()
    a = client.get(STABLE.format(f"{first['slug']}.mp3"), follow_redirects=False)
    b = client.get(STABLE.format(f"{second['slug']}.mp3"), follow_redirects=False)
    assert _query(a.headers["location"])["X-Amz-Signature"] != _query(b.headers["location"])["X-Amz-Signature"]


@pytest.mark.parametrize("status", ["draft", "offline"])
def test_unpublished_status_never_reveals_a_location(client, episode_factory, status):
    episode = episode_factory(status=status)
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert response.status_code == 404
    assert "location" not in {k.lower() for k in response.headers}


@pytest.mark.parametrize("key", ["", "   "])
def test_empty_or_whitespace_object_key_returns_404(client, episode_factory, key):
    """Empty keys are treated as unavailable, not signed (which would 500)."""
    episode = episode_factory(audio_object_key=key)
    response = client.get(STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"
    assert "location" not in {k.lower() for k in response.headers}
