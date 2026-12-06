"""Shared fixtures.

The suite runs against a real PostgreSQL 16 database and a real S3-compatible
endpoint (moto, over loopback HTTP).  Nothing is stubbed at the HTTP boundary.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import Settings  # noqa: E402
from app.core.db import make_engine  # noqa: E402
from app.core.models import Episode  # noqa: E402
from app.main import create_app  # noqa: E402

ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")

DEFAULT_ACCESS_KEY = "AKIATESTKEY0000001"
DEFAULT_SECRET_KEY = "test-secret-key-0000000000000000000000001"
DEFAULT_SALT = "unit-test-salt-not-for-production"


def pytest_configure(config):
    config.addinivalue_line("markers", "postgres: live PostgreSQL 16 database")
    config.addinivalue_line("markers", "objectstore: live S3-compatible endpoint")


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise pytest.UsageError(
            f"{name} is required: start PostgreSQL 16 and export the DSN before running pytest"
        )
    return value


@pytest.fixture(scope="session", autouse=True)
def environment():
    """Default, obviously fake environment for every test process."""
    dsn = _required("PODCAST_TEST_DSN")
    defaults = {
        "PODCAST_DSN": dsn,
        "PODCAST_S3_BUCKET": "podcast-private-test",
        "PODCAST_S3_REGION": "us-east-1",
        "PODCAST_S3_ENDPOINT_URL": "http://127.0.0.1:9999",
        "PODCAST_S3_ACCESS_KEY_ID": DEFAULT_ACCESS_KEY,
        "PODCAST_S3_SECRET_ACCESS_KEY": DEFAULT_SECRET_KEY,
        "PODCAST_S3_ADDRESSING_STYLE": "path",
        "PODCAST_PLAY_URL_TTL_SECONDS": "7200",
        "PODCAST_STABLE_LINK_TTL_SECONDS": "600",
        "PODCAST_RATE_LIMIT_PER_MINUTE": "60",
        "PODCAST_RATE_LIMIT_BACKEND": "postgres",
        "PODCAST_IP_HASH_SALT": DEFAULT_SALT,
        "PODCAST_TRUST_PROXY": "true",
        "PODCAST_REQUEST_LOG_ENABLED": "true",
    }
    for key, value in defaults.items():
        os.environ.setdefault(key, value)
    # Credentials must match what the signature tests verify with, regardless of
    # whatever the host machine exports; tests never talk to a real bucket.
    os.environ["PODCAST_S3_ACCESS_KEY_ID"] = DEFAULT_ACCESS_KEY
    os.environ["PODCAST_S3_SECRET_ACCESS_KEY"] = DEFAULT_SECRET_KEY
    os.environ["PODCAST_S3_BUCKET"] = "podcast-private-test"
    os.environ["PODCAST_S3_REGION"] = "us-east-1"
    os.environ["PODCAST_S3_ENDPOINT_URL"] = "http://127.0.0.1:9999"
    os.environ["PODCAST_IP_HASH_SALT"] = DEFAULT_SALT
    yield


@pytest.fixture(scope="session")
def test_dsn(environment) -> str:
    return os.environ["PODCAST_TEST_DSN"]


@pytest.fixture(scope="session")
def migrated(test_dsn) -> str:
    """Apply the real Alembic migration once per session."""
    env = os.environ.copy()
    env["PODCAST_DSN"] = test_dsn
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed:\n{result.stdout}\n{result.stderr}")
    return test_dsn


@pytest.fixture(scope="session")
def engine(test_dsn, migrated):
    created = make_engine(test_dsn)
    yield created
    created.dispose()


@pytest.fixture(autouse=True)
def clean_tables(engine):
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE podcast_request_log, podcast_rate_limit_counter, podcast_episode"
                " RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture
def settings(environment) -> Settings:
    return Settings.from_env()


@pytest.fixture
def app(settings):
    application = create_app(settings)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def frozen_time(app):
    """Freeze the app clock mid-minute so window tests cannot straddle a boundary."""
    moment = dt.datetime.now(dt.timezone.utc).replace(second=10, microsecond=0)
    app.state.clock = lambda: moment
    return moment


@pytest.fixture
def session_factory(app):
    return app.state.session_factory


_counter = {"n": 0}


@pytest.fixture
def episode_factory(session_factory):
    def make(**overrides) -> dict:
        _counter["n"] += 1
        slug = overrides.get("slug") or f"episode-{_counter['n']:03d}"
        values = {
            "id": uuid.uuid4(),
            "org_id": ORG_ID,
            "site_id": SITE_ID,
            "slug": slug,
            "title": f"Episode {_counter['n']}",
            "hosting_mode": "self_hosted",
            "status": "published",
            "audio_object_key": f"podcast/2026/{slug}.mp3",
            "audio_ext": "mp3",
            "content_type": "audio/mpeg",
        }
        values.update(overrides)
        with session_factory() as session:
            session.add(Episode(**values))
            session.commit()
        return values

    return make


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def moto_endpoint():
    """A live in-process S3-compatible endpoint on loopback."""
    from moto.server import ThreadedMotoServer

    port = free_port()
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.stop()


@pytest.fixture(scope="session")
def moto_bucket(moto_endpoint):
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        endpoint_url=moto_endpoint,
        aws_access_key_id=DEFAULT_ACCESS_KEY,
        aws_secret_access_key=DEFAULT_SECRET_KEY,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    bucket = "podcast-private-test"
    client.create_bucket(Bucket=bucket)
    yield {"bucket": bucket, "client": client, "endpoint": moto_endpoint}


@pytest.fixture
def log_rows(engine):
    def rows():
        with engine.connect() as connection:
            result = connection.execute(
                text(
                    "SELECT slug, status_code, ip_masked, user_agent, episode_id, requested_at"
                    " FROM podcast_request_log ORDER BY id"
                )
            )
            return [dict(row._mapping) for row in result]

    return rows


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False)
