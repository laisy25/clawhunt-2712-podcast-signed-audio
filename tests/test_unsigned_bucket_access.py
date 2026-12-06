"""Live object store: unsigned reads are refused, signed links work.

The endpoint is moto's S3 server bound to loopback; every request below is a
real HTTP request, not a mock call.
"""
from __future__ import annotations

import dataclasses
import uuid

import httpx
import pytest

from conftest import DEFAULT_ACCESS_KEY, DEFAULT_SECRET_KEY

pytestmark = pytest.mark.objectstore

STABLE = "/podcast/audio/{}"
OBJECT_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 400


def _http() -> httpx.Client:
    # Loopback traffic must not go through the workstation proxy.
    return httpx.Client(trust_env=False, timeout=15.0)


@pytest.fixture
def stored_object(moto_bucket):
    key = "podcast/2026/signed-episode.mp3"
    moto_bucket["client"].put_object(
        Bucket=moto_bucket["bucket"],
        Key=key,
        Body=OBJECT_BYTES,
        ContentType="audio/mpeg",
    )
    return {"key": key, "bucket": moto_bucket["bucket"], "endpoint": moto_bucket["endpoint"]}


def test_unsigned_get_is_denied(stored_object):
    url = f"{stored_object['endpoint']}/{stored_object['bucket']}/{stored_object['key']}"
    with _http() as http:
        response = http.get(url)
    assert response.status_code == 403
    # The store answers 403 without echoing the object; either way no audio leaks.
    assert response.content != OBJECT_BYTES
    assert response.content == b""


def test_unsigned_head_is_denied(stored_object):
    url = f"{stored_object['endpoint']}/{stored_object['bucket']}/{stored_object['key']}"
    with _http() as http:
        response = http.head(url)
    assert response.status_code == 403


def test_unsigned_read_of_a_second_key_is_also_denied(stored_object):
    endpoint = stored_object["endpoint"]
    bucket = stored_object["bucket"]
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        endpoint_url=endpoint,
        aws_access_key_id=DEFAULT_ACCESS_KEY,
        aws_secret_access_key=DEFAULT_SECRET_KEY,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    client.put_object(
        Bucket=bucket, Key="podcast/2026/second.mp3", Body=OBJECT_BYTES, ContentType="audio/mpeg"
    )
    with _http() as http:
        response = http.get(f"{endpoint}/{bucket}/podcast/2026/second.mp3")
    assert response.status_code == 403


def test_presigned_get_returns_the_audio(stored_object):
    url = stored_object["endpoint"]
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        endpoint_url=url,
        aws_access_key_id=DEFAULT_ACCESS_KEY,
        aws_secret_access_key=DEFAULT_SECRET_KEY,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    signed = client.generate_presigned_url(
        "get_object",
        Params={"Bucket": stored_object["bucket"], "Key": stored_object["key"]},
        ExpiresIn=600,
    )
    with _http() as http:
        response = http.get(signed)
    assert response.status_code == 200
    assert response.content == OBJECT_BYTES
    assert response.headers["content-type"] == "audio/mpeg"


def test_end_to_end_stable_link_redirects_to_a_working_signed_url(
    settings, episode_factory, stored_object
):
    """Seed -> 302 -> follow the Location -> audio bytes from the object store."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    object_endpoint = stored_object["endpoint"]
    object_settings = dataclasses.replace(
        settings,
        s3_endpoint_url=object_endpoint,
        s3_bucket=stored_object["bucket"],
        s3_access_key_id=DEFAULT_ACCESS_KEY,
        s3_secret_access_key=DEFAULT_SECRET_KEY,
    )
    application = create_app(object_settings)
    episode = episode_factory(
        slug="signed-episode",
        audio_object_key=stored_object["key"],
        audio_ext="mp3",
        content_type="audio/mpeg",
    )
    try:
        with TestClient(application) as client:
            redirect = client.get(
                STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False
            )
        assert redirect.status_code == 302
        with _http() as http:
            audio = http.get(redirect.headers["location"])
        assert audio.status_code == 200
        assert audio.content == OBJECT_BYTES
        assert audio.headers["content-type"] == "audio/mpeg"
    finally:
        application.state.engine.dispose()


def test_deleted_episode_cannot_be_played_even_though_the_object_exists(
    settings, episode_factory, stored_object
):
    """The object still exists in the bucket, but the stable link must 404."""
    import datetime as dt

    from fastapi.testclient import TestClient

    from app.main import create_app

    object_settings = dataclasses.replace(
        settings,
        s3_endpoint_url=stored_object["endpoint"],
        s3_bucket=stored_object["bucket"],
    )
    application = create_app(object_settings)
    episode = episode_factory(
        slug="removed-episode",
        audio_object_key=stored_object["key"],
        deleted_at=dt.datetime.now(dt.timezone.utc),
    )
    try:
        with TestClient(application) as client:
            response = client.get(
                STABLE.format(f"{episode['slug']}.mp3"), follow_redirects=False
            )
        assert response.status_code == 404
    finally:
        application.state.engine.dispose()
