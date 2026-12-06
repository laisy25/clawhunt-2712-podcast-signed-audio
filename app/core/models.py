"""ORM models for the podcast module.

Business tables carry the platform-wide columns (id/org_id/site_id/created_at/
created_by/updated_at/deleted_at) and use soft deletes.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Episode(Base):
    """A podcast episode.  Only published + self_hosted rows are playable."""

    __tablename__ = "podcast_episode"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published', 'offline')",
            name="ck_podcast_episode_status",
        ),
        CheckConstraint(
            "hosting_mode IN ('self_hosted', 'external')",
            name="ck_podcast_episode_hosting_mode",
        ),
        CheckConstraint(
            "(hosting_mode = 'external' AND audio_object_key IS NULL)"
            " OR (hosting_mode = 'self_hosted' AND audio_object_key IS NOT NULL)",
            name="ck_podcast_episode_object_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    hosting_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    audio_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    audio_ext: Mapped[str | None] = mapped_column(String(8), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RequestLog(Base):
    """One row per stable-link request, with the client IP masked to /24 or /48."""

    __tablename__ = "podcast_request_log"
    __table_args__ = (
        Index("ix_podcast_request_log_slug_at", "slug", "requested_at"),
        Index("ix_podcast_request_log_at", "requested_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    episode_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("podcast_episode.id", ondelete="SET NULL"), nullable=True
    )
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    ip_masked: Mapped[str] = mapped_column(String(64), nullable=False)
    user_agent: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class RateLimitCounter(Base):
    """Fixed-window counter; the composite primary key is the atomic upsert target."""

    __tablename__ = "podcast_rate_limit_counter"

    scope_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
