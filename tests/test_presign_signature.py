"""The signed link is a real SigV4 presigned URL, checked independently."""
from __future__ import annotations

import datetime as dt
from urllib.parse import urlsplit, urlunsplit

import pytest

from conftest import DEFAULT_SECRET_KEY
from scripts.verify_presign import PresignVerificationError, verify

PLAY_URL = "/api/mini/podcast/episodes/{}/play-url"
STABLE = "/podcast/audio/{}"


def _stable_location(client, slug, ext="mp3") -> str:
    response = client.get(STABLE.format(f"{slug}.{ext}"), follow_redirects=False)
    assert response.status_code == 302
    return response.headers["location"]


def test_stable_link_signature_verifies_against_the_secret_key(client, episode_factory):
    episode = episode_factory()
    location = _stable_location(client, episode["slug"])
    result = verify(location, DEFAULT_SECRET_KEY)
    assert result["signature_valid"] is True
    assert result["expired"] is False
    assert result["expires_in"] == 600


def test_stable_link_expiry_is_exactly_ten_minutes(client, episode_factory):
    episode = episode_factory()
    location = _stable_location(client, episode["slug"])
    parsed = verify(location, DEFAULT_SECRET_KEY)
    issued_at = dt.datetime.fromisoformat(parsed["issued_at"])
    expires_at = dt.datetime.fromisoformat(parsed["expires_at"])
    assert expires_at - issued_at == dt.timedelta(minutes=10)


def test_stable_link_signature_covers_the_object_key(client, episode_factory):
    episode = episode_factory()
    location = _stable_location(client, episode["slug"])
    parts = urlsplit(location)
    tampered_path = parts.path.replace(".mp3", "-other.mp3")
    tampered = urlunsplit((parts.scheme, parts.netloc, tampered_path, parts.query, ""))
    assert verify(tampered, DEFAULT_SECRET_KEY)["signature_valid"] is False


def test_stable_link_signature_covers_the_expiry_parameter(client, episode_factory):
    episode = episode_factory()
    location = _stable_location(client, episode["slug"])
    tampered = location.replace("X-Amz-Expires=600", "X-Amz-Expires=7200")
    assert verify(tampered, DEFAULT_SECRET_KEY)["signature_valid"] is False


def test_wrong_secret_key_does_not_verify(client, episode_factory):
    episode = episode_factory()
    location = _stable_location(client, episode["slug"])
    assert verify(location, DEFAULT_SECRET_KEY + "-wrong")["signature_valid"] is False


def test_play_url_signature_verifies_and_expires_in_two_hours(client, episode_factory):
    episode = episode_factory()
    url = client.get(PLAY_URL.format(episode["id"])).json()["url"]
    result = verify(url, DEFAULT_SECRET_KEY)
    assert result["signature_valid"] is True
    assert result["expires_in"] == 7200


def test_presigned_url_points_at_the_configured_bucket(client, episode_factory):
    episode = episode_factory()
    location = _stable_location(client, episode["slug"])
    result = verify(location, DEFAULT_SECRET_KEY)
    assert result["bucket"] == "podcast-private-test"
    assert result["key"] == episode["audio_object_key"]


def test_missing_signature_is_rejected():
    with pytest.raises(PresignVerificationError):
        verify("http://127.0.0.1:9999/bucket/key", DEFAULT_SECRET_KEY)
