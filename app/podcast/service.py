"""Playback-link issuance rules.

Both endpoints share one rule set: an episode must exist (not soft deleted),
be ``published`` and be ``hosting_mode=self_hosted`` with an object key.  Every
other case is reported as "not found" so the endpoints cannot be used to probe
which unpublished slugs exist.
"""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..core.models import Episode
from ..storage.presign import ObjectStoragePresigner, PresignedGet, content_type_for, utcnow


class EpisodeNotAvailable(Exception):
    """The episode is missing, deleted, unpublished or not self hosted."""

    code = "episode_not_found"


@dataclass(frozen=True)
class PlaybackTicket:
    episode_id: str
    slug: str
    url: str
    expires_at: dt.datetime
    expires_in: int
    content_type: str

    @classmethod
    def from_presigned(
        cls, episode: Episode, presigned: PresignedGet, content_type: str
    ) -> "PlaybackTicket":
        return cls(
            episode_id=str(episode.id),
            slug=episode.slug,
            url=presigned.url,
            expires_at=presigned.expires_at,
            expires_in=presigned.expires_in,
            content_type=content_type,
        )


def _playable_statement():
    return select(Episode).where(
        Episode.deleted_at.is_(None),
        Episode.status == "published",
        Episode.hosting_mode == "self_hosted",
        Episode.audio_object_key.is_not(None),
        func.length(func.trim(Episode.audio_object_key)) > 0,
    )


class PodcastService:
    def __init__(self, session: Session, presigner: ObjectStoragePresigner, settings: Settings) -> None:
        self._session = session
        self._presigner = presigner
        self._settings = settings

    def play_url(
        self,
        episode_id: str | uuid.UUID,
        *,
        org_id: uuid.UUID | None = None,
        now: dt.datetime | None = None,
    ) -> PlaybackTicket:
        """Two-hour signed link for the mini program player."""
        try:
            wanted_id = episode_id if isinstance(episode_id, uuid.UUID) else uuid.UUID(str(episode_id))
        except (ValueError, AttributeError, TypeError) as exc:
            raise EpisodeNotAvailable("episode id is not a UUID") from exc

        statement = _playable_statement().where(Episode.id == wanted_id)
        if org_id is not None:
            statement = statement.where(Episode.org_id == org_id)
        episode = self._session.execute(statement).scalar_one_or_none()
        if episode is None:
            raise EpisodeNotAvailable(f"episode {episode_id} is not playable")

        issued_at = now or utcnow()
        presigned = self._presigner.presigned_get(
            episode.audio_object_key,
            self._settings.play_url_ttl_seconds,
            now=issued_at,
        )
        return PlaybackTicket.from_presigned(
            episode, presigned, self._episode_content_type(episode)
        )

    def stable_link(
        self, slug: str, extension: str, *, now: dt.datetime | None = None
    ) -> PlaybackTicket:
        """Ten-minute signed link behind the public RSS enclosure URL."""
        if not slug or not extension:
            raise EpisodeNotAvailable("slug and extension are required")
        statement = _playable_statement().where(Episode.slug == slug)
        episode = self._session.execute(statement).scalar_one_or_none()
        if episode is None:
            raise EpisodeNotAvailable(f"episode {slug!r} is not playable")
        if (episode.audio_ext or "").lower() != extension.lower():
            raise EpisodeNotAvailable(
                f"episode {slug!r} is not available as .{extension}"
            )

        issued_at = now or utcnow()
        presigned = self._presigner.presigned_get(
            episode.audio_object_key,
            self._settings.stable_link_ttl_seconds,
            now=issued_at,
        )
        return PlaybackTicket.from_presigned(
            episode, presigned, self._episode_content_type(episode)
        )

    @staticmethod
    def _episode_content_type(episode: Episode) -> str:
        return episode.content_type or content_type_for(episode.audio_ext)
