"""GET /api/mini/podcast/episodes/{id}/play-url"""
from __future__ import annotations

import datetime as dt
import uuid
from urllib.parse import parse_qs, urlsplit

from conftest import ORG_ID

PLAY_URL = "/api/mini/podcast/episodes/{}/play-url"


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def test_published_self_hosted_episode_gets_a_two_hour_link(client, episode_factory):
    episode = episode_factory()
    response = client.get(PLAY_URL.format(episode["id"]))
    assert response.status_code == 200
    body = response.json()
    assert body["episode_id"] == str(episode["id"])
    assert body["slug"] == episode["slug"]
    assert body["expires_in"] == 7200
    assert body["hosting_mode"] == "self_hosted"
    assert _query(body["url"])["X-Amz-Expires"] == ["7200"]


def test_play_url_points_at_the_private_object_key(client, episode_factory):
    episode = episode_factory()
    body = client.get(PLAY_URL.format(episode["id"])).json()
    assert episode["audio_object_key"] in urlsplit(body["url"]).path


def test_expires_at_is_two_hours_after_now(client, episode_factory):
    episode = episode_factory()
    before = dt.datetime.now(dt.timezone.utc)
    body = client.get(PLAY_URL.format(episode["id"])).json()
    expires_at = dt.datetime.fromisoformat(body["expires_at"])
    assert dt.timedelta(hours=2) - dt.timedelta(seconds=30) <= expires_at - before
    assert expires_at - before <= dt.timedelta(hours=2) + dt.timedelta(seconds=30)


def test_content_type_is_returned_for_the_player(client, episode_factory):
    episode = episode_factory()
    body = client.get(PLAY_URL.format(episode["id"])).json()
    assert body["content_type"] == "audio/mpeg"


def test_explicit_content_type_wins_over_the_extension(client, episode_factory):
    episode = episode_factory(content_type="audio/mp4", audio_ext="m4a", audio_object_key="podcast/x.m4a")
    body = client.get(PLAY_URL.format(episode["id"])).json()
    assert body["content_type"] == "audio/mp4"


def test_draft_episode_is_not_playable(client, episode_factory):
    episode = episode_factory(status="draft")
    response = client.get(PLAY_URL.format(episode["id"]))
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"


def test_unpublished_offline_episode_is_not_playable(client, episode_factory):
    episode = episode_factory(status="offline")
    assert client.get(PLAY_URL.format(episode["id"])).status_code == 404


def test_soft_deleted_episode_is_not_playable(client, episode_factory):
    episode = episode_factory(deleted_at=dt.datetime.now(dt.timezone.utc))
    assert client.get(PLAY_URL.format(episode["id"])).status_code == 404


def test_external_hosting_episode_gets_no_presigned_link(client, episode_factory):
    episode = episode_factory(hosting_mode="external", audio_object_key=None, audio_ext=None)
    response = client.get(PLAY_URL.format(episode["id"]))
    assert response.status_code == 404


def test_unknown_episode_returns_404(client):
    assert client.get(PLAY_URL.format(uuid.uuid4())).status_code == 404


def test_invalid_uuid_returns_404_not_500(client):
    response = client.get(PLAY_URL.format("not-a-uuid"))
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"


def test_org_header_scopes_the_lookup(client, episode_factory):
    episode = episode_factory()
    response = client.get(PLAY_URL.format(episode["id"]), headers={"X-Org-Id": str(ORG_ID)})
    assert response.status_code == 200


def test_foreign_org_cannot_play_the_episode(client, episode_factory):
    episode = episode_factory()
    other_org = uuid.uuid4()
    response = client.get(PLAY_URL.format(episode["id"]), headers={"X-Org-Id": str(other_org)})
    assert response.status_code == 404


def test_malformed_org_header_is_a_400(client, episode_factory):
    episode = episode_factory()
    response = client.get(PLAY_URL.format(episode["id"]), headers={"X-Org-Id": "nope"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_org_id"


def test_configured_ttl_is_honoured(episode_factory, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.config import Settings
    from app.main import create_app

    monkeypatch.setenv("PODCAST_PLAY_URL_TTL_SECONDS", "3600")
    application = create_app(Settings.from_env())
    episode = episode_factory()
    try:
        with TestClient(application) as short_lived:
            body = short_lived.get(PLAY_URL.format(episode["id"])).json()
    finally:
        application.state.engine.dispose()
    assert body["expires_in"] == 3600
    assert _query(body["url"])["X-Amz-Expires"] == ["3600"]


def test_play_url_is_get_only(client, episode_factory):
    episode = episode_factory()
    assert client.post(PLAY_URL.format(episode["id"])).status_code == 405


def test_signature_is_present_in_the_returned_url(client, episode_factory):
    episode = episode_factory()
    query = _query(client.get(PLAY_URL.format(episode["id"])).json()["url"])
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-SignedHeaders"] == ["host"]
    assert len(query["X-Amz-Signature"][0]) == 64


def test_empty_object_key_is_not_playable(client, episode_factory):
    """An empty key is not "present": the endpoint must 404, never 500."""
    episode = episode_factory(audio_object_key="")
    response = client.get(PLAY_URL.format(episode["id"]))
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"
