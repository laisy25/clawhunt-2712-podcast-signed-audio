"""S3-compatible presigned GET URLs.

Signing is done locally by botocore: no request is made to the object store when
a link is issued, so a private bucket stays private and the app never proxies
audio bytes.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import boto3
from botocore.config import Config

from ..core.config import Settings

#: Audio extensions we are willing to serve and the Content-Type they map to.
EXTENSION_CONTENT_TYPES: dict[str, str] = {
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
}

#: SigV4 presigned URLs cannot live longer than seven days; we stay far below.
MAX_PRESIGN_SECONDS = 7 * 24 * 60 * 60

DEFAULT_CONTENT_TYPE = "application/octet-stream"


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def content_type_for(extension: str | None) -> str:
    if not extension:
        return DEFAULT_CONTENT_TYPE
    return EXTENSION_CONTENT_TYPES.get(extension.lower(), DEFAULT_CONTENT_TYPE)


@dataclass(frozen=True)
class PresignedGet:
    url: str
    expires_in: int
    expires_at: dt.datetime


class ObjectStoragePresigner:
    """Thin wrapper around ``boto3.client('s3').generate_presigned_url``."""

    def __init__(self, settings: Settings, client=None) -> None:
        self._settings = settings
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = boto3.client(
                "s3",
                region_name=self._settings.s3_region,
                endpoint_url=self._settings.s3_endpoint_url,
                aws_access_key_id=self._settings.s3_access_key_id,
                aws_secret_access_key=self._settings.s3_secret_access_key,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": self._settings.s3_addressing_style},
                    retries={"max_attempts": 2, "mode": "standard"},
                ),
            )
        return self._client

    def presigned_get(
        self, object_key: str, ttl_seconds: int, *, now: dt.datetime | None = None
    ) -> PresignedGet:
        if not object_key or not object_key.strip():
            raise ValueError("object_key must not be empty")
        if not 0 < ttl_seconds <= MAX_PRESIGN_SECONDS:
            raise ValueError(
                f"ttl_seconds must be between 1 and {MAX_PRESIGN_SECONDS}, got {ttl_seconds}"
            )
        issued_at = now or utcnow()
        url = self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._settings.s3_bucket, "Key": object_key},
            ExpiresIn=ttl_seconds,
        )
        return PresignedGet(
            url=url,
            expires_in=ttl_seconds,
            expires_at=issued_at + dt.timedelta(seconds=ttl_seconds),
        )
