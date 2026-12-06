"""Create the database (if needed), apply migrations and optionally seed demo rows.

    python scripts/bootstrap_db.py --dsn postgresql+psycopg://app@127.0.0.1:5432/podcast
    python scripts/bootstrap_db.py --create --reset --seed-demo
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.core.db import normalise_dsn  # noqa: E402
from app.core.models import Episode  # noqa: E402

DEMO = [
    {
        "slug": "founder-ep-012",
        "title": "Episode 012: why we opened the first member space",
        "status": "published",
        "ext": "mp3",
    },
    {
        "slug": "founder-ep-013",
        "title": "Episode 013: offline after the season ended",
        "status": "offline",
        "ext": "mp3",
    },
    {
        "slug": "founder-ep-014",
        "title": "Episode 014: removed by the editor",
        "status": "published",
        "ext": "m4a",
    },
]


def ensure_database(dsn: str) -> None:
    url = make_url(normalise_dsn(dsn))
    database = url.database
    admin = url.set(database="postgres")
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": database}
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{database}"'))
                print(f"created database {database}")
    finally:
        engine.dispose()


def reset_schema(dsn: str) -> None:
    engine = create_engine(normalise_dsn(dsn))
    try:
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        print("schema reset")
    finally:
        engine.dispose()


def migrate(dsn: str) -> None:
    from alembic import command
    from alembic.config import Config

    os.environ["PODCAST_DSN"] = dsn
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    command.upgrade(config, "head")
    print("migrated to head")


def seed(dsn: str) -> None:
    engine = create_engine(normalise_dsn(dsn))
    now = dt.datetime.now(dt.timezone.utc)
    org_id = uuid.UUID("11111111-1111-4111-8111-111111111111")
    try:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM podcast_request_log"), {}
            )
            connection.execute(text("DELETE FROM podcast_rate_limit_counter"), {})
            for row in DEMO:
                connection.execute(
                    text("DELETE FROM podcast_episode WHERE slug = :slug"), {"slug": row["slug"]}
                )
        with engine.begin() as connection:
            for index, row in enumerate(DEMO):
                connection.execute(
                    text(
                        "INSERT INTO podcast_episode"
                        " (id, org_id, slug, title, hosting_mode, status,"
                        "  audio_object_key, audio_ext, content_type, published_at, deleted_at)"
                        " VALUES (:id, :org_id, :slug, :title, 'self_hosted', :status,"
                        "  :object_key, :ext, :content_type, :published_at, :deleted_at)"
                    ),
                    {
                        "id": uuid.uuid5(uuid.NAMESPACE_URL, f"podcast-2712/{row['slug']}"),
                        "org_id": org_id,
                        "slug": row["slug"],
                        "title": row["title"],
                        "status": row["status"],
                        "object_key": f"podcast/2026/{row['slug']}.{row['ext']}",
                        "ext": row["ext"],
                        "content_type": "audio/mpeg" if row["ext"] == "mp3" else "audio/mp4",
                        "published_at": now - dt.timedelta(days=10 - index),
                        "deleted_at": now if row["slug"] == "founder-ep-014" else None,
                    },
                )
        print(f"seeded {len(DEMO)} demo episodes")
    finally:
        engine.dispose()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=os.environ.get("PODCAST_DSN"))
    parser.add_argument("--create", action="store_true", help="create the database if missing")
    parser.add_argument("--reset", action="store_true", help="drop and recreate the public schema")
    parser.add_argument("--seed-demo", action="store_true")
    args = parser.parse_args(argv)
    if not args.dsn:
        parser.error("--dsn or PODCAST_DSN is required")
    dsn = normalise_dsn(args.dsn)
    if args.create:
        ensure_database(dsn)
    if args.reset:
        reset_schema(dsn)
    migrate(dsn)
    if args.seed_demo:
        seed(dsn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
