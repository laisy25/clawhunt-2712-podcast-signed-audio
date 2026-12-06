"""Configuration is environment-only and fails closed."""
from __future__ import annotations

import pytest

from app.core.config import PLAY_URL_TTL_CAP_SECONDS, ConfigError, Settings

REQUIRED = [
    "PODCAST_DSN",
    "PODCAST_S3_BUCKET",
    "PODCAST_S3_REGION",
    "PODCAST_S3_ACCESS_KEY_ID",
    "PODCAST_S3_SECRET_ACCESS_KEY",
    "PODCAST_IP_HASH_SALT",
]


def _settings(**overrides) -> Settings:
    import os

    for key, value in overrides.items():
        os.environ[key] = str(value)
    try:
        return Settings.from_env()
    finally:
        for key in overrides:
            os.environ.pop(key, None)


def test_settings_loads_from_environment(settings):
    assert settings.play_url_ttl_seconds == 7200
    assert settings.stable_link_ttl_seconds == 600
    assert settings.rate_limit_per_minute == 60
    assert settings.rate_limit_backend == "postgres"
    assert settings.s3_bucket == "podcast-private-test"


def test_rate_limit_manifest_matches_the_code_defaults(settings):
    import json
    from pathlib import Path

    manifest = json.loads(
        (Path(__file__).resolve().parents[1] / "deploy" / "rate-limit.json").read_text(
            encoding="utf-8"
        )
    )["stableLink"]
    assert manifest["limitPerMinute"] == settings.rate_limit_per_minute == 60
    assert manifest["windowSeconds"] == 60
    assert settings.rate_limit_backend in manifest["backends"]
    assert manifest["onExceed"]["status"] == 429


def test_settings_is_frozen(settings):
    with pytest.raises(Exception):
        settings.play_url_ttl_seconds = 1  # type: ignore[misc]


@pytest.mark.parametrize("name", REQUIRED)
def test_missing_required_variable_is_rejected(monkeypatch, name):
    monkeypatch.delenv(name, raising=False)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_play_url_ttl_cannot_exceed_two_hours(monkeypatch):
    monkeypatch.setenv("PODCAST_PLAY_URL_TTL_SECONDS", str(PLAY_URL_TTL_CAP_SECONDS + 1))
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_stable_link_ttl_cannot_exceed_ten_minutes(monkeypatch):
    monkeypatch.setenv("PODCAST_STABLE_LINK_TTL_SECONDS", "601")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_unknown_rate_limit_backend_is_rejected(monkeypatch):
    monkeypatch.setenv("PODCAST_RATE_LIMIT_BACKEND", "memcached")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_redis_backend_requires_a_url(monkeypatch):
    monkeypatch.setenv("PODCAST_RATE_LIMIT_BACKEND", "redis")
    monkeypatch.delenv("PODCAST_REDIS_URL", raising=False)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_short_ip_salt_is_rejected(monkeypatch):
    monkeypatch.setenv("PODCAST_IP_HASH_SALT", "short")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_non_numeric_ttl_is_rejected(monkeypatch):
    monkeypatch.setenv("PODCAST_PLAY_URL_TTL_SECONDS", "two hours")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_trust_proxy_defaults_to_false(monkeypatch):
    monkeypatch.delenv("PODCAST_TRUST_PROXY", raising=False)
    assert Settings.from_env().trust_proxy is False


def test_dsn_normalisation_accepts_plain_postgres_url():
    from app.core.db import normalise_dsn

    assert normalise_dsn("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"


def test_dsn_normalisation_rejects_sqlite():
    from app.core.db import normalise_dsn

    with pytest.raises(ValueError):
        normalise_dsn("sqlite:///tmp.db")
