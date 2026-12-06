"""Runtime configuration.

Every value is read from the environment at process start; nothing is baked into
the image and no secret has a default.  See ``README.md`` for the full list.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

PLAY_URL_TTL_CAP_SECONDS = 2 * 60 * 60
STABLE_LINK_TTL_CAP_SECONDS = 10 * 60


class ConfigError(RuntimeError):
    """Raised when a required variable is missing or a value is out of range."""


def _text(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value.strip() == "":
        raise ConfigError(f"missing required environment variable {name}")
    return value.strip()


def _optional_text(name: str) -> str | None:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:  # pragma: no cover - operator mistake
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be a positive integer, got {value}")
    return value


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable settings object; construct with :meth:`from_env`."""

    dsn: str
    s3_bucket: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_endpoint_url: str | None
    s3_addressing_style: str
    play_url_ttl_seconds: int
    stable_link_ttl_seconds: int
    rate_limit_per_minute: int
    rate_limit_backend: str
    redis_url: str | None
    ip_hash_salt: str
    trust_proxy: bool
    request_log_enabled: bool

    @classmethod
    def from_env(cls) -> "Settings":
        backend = (os.environ.get("PODCAST_RATE_LIMIT_BACKEND") or "postgres").strip().lower()
        if backend not in {"postgres", "redis"}:
            raise ConfigError(
                "PODCAST_RATE_LIMIT_BACKEND must be 'postgres' or 'redis'"
            )
        style = (os.environ.get("PODCAST_S3_ADDRESSING_STYLE") or "path").strip().lower()
        if style not in {"path", "virtual"}:
            raise ConfigError("PODCAST_S3_ADDRESSING_STYLE must be 'path' or 'virtual'")
        settings = cls(
            dsn=_text("PODCAST_DSN"),
            s3_bucket=_text("PODCAST_S3_BUCKET"),
            s3_region=_text("PODCAST_S3_REGION"),
            s3_access_key_id=_text("PODCAST_S3_ACCESS_KEY_ID"),
            s3_secret_access_key=_text("PODCAST_S3_SECRET_ACCESS_KEY"),
            s3_endpoint_url=_optional_text("PODCAST_S3_ENDPOINT_URL"),
            s3_addressing_style=style,
            play_url_ttl_seconds=_int("PODCAST_PLAY_URL_TTL_SECONDS", PLAY_URL_TTL_CAP_SECONDS),
            stable_link_ttl_seconds=_int(
                "PODCAST_STABLE_LINK_TTL_SECONDS", STABLE_LINK_TTL_CAP_SECONDS
            ),
            rate_limit_per_minute=_int("PODCAST_RATE_LIMIT_PER_MINUTE", 60),
            rate_limit_backend=backend,
            redis_url=_optional_text("PODCAST_REDIS_URL"),
            ip_hash_salt=_text("PODCAST_IP_HASH_SALT"),
            trust_proxy=_flag("PODCAST_TRUST_PROXY", False),
            request_log_enabled=_flag("PODCAST_REQUEST_LOG_ENABLED", True),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.play_url_ttl_seconds > PLAY_URL_TTL_CAP_SECONDS:
            raise ConfigError(
                "PODCAST_PLAY_URL_TTL_SECONDS must be <= "
                f"{PLAY_URL_TTL_CAP_SECONDS} (the product contract is 2 hours)"
            )
        if self.stable_link_ttl_seconds > STABLE_LINK_TTL_CAP_SECONDS:
            raise ConfigError(
                "PODCAST_STABLE_LINK_TTL_SECONDS must be <= "
                f"{STABLE_LINK_TTL_CAP_SECONDS} (the product contract is 10 minutes)"
            )
        if self.rate_limit_per_minute < 1 or self.rate_limit_per_minute > 6000:
            raise ConfigError("PODCAST_RATE_LIMIT_PER_MINUTE must be between 1 and 6000")
        if len(self.ip_hash_salt) < 8:
            # The salt only needs to make the limiter key non-reversible, but a
            # short salt is trivially brute forced over IPv4 space.
            raise ConfigError("PODCAST_IP_HASH_SALT must be at least 8 characters")
        if self.rate_limit_backend == "redis" and not self.redis_url:
            raise ConfigError("PODCAST_REDIS_URL is required when the backend is redis")
