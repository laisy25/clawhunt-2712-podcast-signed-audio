"""podcast episode, stable-link request log and rate-limit counter

Revision ID: 2712a1
Revises:
Create Date: 2026-12-06 10:30:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "2712a1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "podcast_episode",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("hosting_mode", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("audio_object_key", sa.String(length=512), nullable=True),
        sa.Column("audio_ext", sa.String(length=8), nullable=True),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_podcast_episode"),
        sa.UniqueConstraint("slug", name="uq_podcast_episode_slug"),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'offline')",
            name="ck_podcast_episode_status",
        ),
        sa.CheckConstraint(
            "hosting_mode IN ('self_hosted', 'external')",
            name="ck_podcast_episode_hosting_mode",
        ),
        sa.CheckConstraint(
            "(hosting_mode = 'external' AND audio_object_key IS NULL)"
            " OR (hosting_mode = 'self_hosted' AND audio_object_key IS NOT NULL)",
            name="ck_podcast_episode_object_key",
        ),
    )
    op.create_index("ix_podcast_episode_org_id", "podcast_episode", ["org_id"])
    op.create_index(
        "ix_podcast_episode_playable",
        "podcast_episode",
        ["status", "hosting_mode", "deleted_at"],
    )

    op.create_table(
        "podcast_request_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("episode_id", sa.Uuid(), nullable=True),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("ip_masked", sa.String(length=64), nullable=False),
        sa.Column("user_agent", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["episode_id"],
            ["podcast_episode.id"],
            name="fk_podcast_request_log_episode",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_podcast_request_log"),
    )
    op.create_index(
        "ix_podcast_request_log_slug_at",
        "podcast_request_log",
        ["slug", "requested_at"],
    )
    op.create_index(
        "ix_podcast_request_log_at", "podcast_request_log", ["requested_at"]
    )

    op.create_table(
        "podcast_rate_limit_counter",
        sa.Column("scope_key", sa.String(length=160), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint(
            "scope_key", "window_start", name="pk_podcast_rate_limit_counter"
        ),
    )


def downgrade() -> None:
    op.drop_table("podcast_rate_limit_counter")
    op.drop_index("ix_podcast_request_log_at", table_name="podcast_request_log")
    op.drop_index("ix_podcast_request_log_slug_at", table_name="podcast_request_log")
    op.drop_table("podcast_request_log")
    op.drop_index("ix_podcast_episode_playable", table_name="podcast_episode")
    op.drop_index("ix_podcast_episode_org_id", table_name="podcast_episode")
    op.drop_table("podcast_episode")
