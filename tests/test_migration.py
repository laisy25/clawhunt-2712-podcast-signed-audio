"""The Alembic migration is exercised against real, disposable databases."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.db import normalise_dsn

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.postgres

TABLES = {"podcast_episode", "podcast_request_log", "podcast_rate_limit_counter"}


def _admin_dsn() -> str:
    raw = os.environ.get("PODCAST_TEST_ADMIN_DSN")
    if not raw:
        pytest.skip("PODCAST_TEST_ADMIN_DSN is not set")
    return normalise_dsn(raw)


def alembic(*args: str, dsn: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PODCAST_DSN"] = dsn
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def scratch_database():
    admin_dsn = _admin_dsn()
    name = f"podcast2712_mig_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(admin_dsn)
    dsn = url.set(database=name).render_as_string(hide_password=False)
    try:
        yield dsn
    finally:
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin_engine.dispose()


def _tables(dsn: str) -> set[str]:
    engine = create_engine(dsn)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = 'public'"
                )
            ).scalars().all()
        return set(rows)
    finally:
        engine.dispose()


def test_upgrade_creates_the_three_tables(scratch_database):
    result = alembic("upgrade", "head", dsn=scratch_database)
    assert result.returncode == 0, result.stderr
    assert TABLES <= _tables(scratch_database)


def test_upgraded_schema_has_the_request_log_columns(scratch_database):
    assert alembic("upgrade", "head", dsn=scratch_database).returncode == 0
    engine = create_engine(scratch_database)
    try:
        with engine.connect() as connection:
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'podcast_request_log'"
                    )
                ).scalars().all()
            )
    finally:
        engine.dispose()
    assert {
        "requested_at",
        "ip_masked",
        "user_agent",
        "slug",
        "status_code",
        "episode_id",
    } <= columns


def test_revision_is_recorded(scratch_database):
    assert alembic("upgrade", "head", dsn=scratch_database).returncode == 0
    result = alembic("current", dsn=scratch_database)
    assert result.returncode == 0, result.stderr
    assert "2712a1" in result.stdout


def test_downgrade_removes_every_table_and_upgrade_reapplies(scratch_database):
    assert alembic("upgrade", "head", dsn=scratch_database).returncode == 0
    assert TABLES <= _tables(scratch_database)
    down = alembic("downgrade", "base", dsn=scratch_database)
    assert down.returncode == 0, down.stderr
    assert not (TABLES & _tables(scratch_database))
    assert alembic("upgrade", "head", dsn=scratch_database).returncode == 0
    assert TABLES <= _tables(scratch_database)


def test_checks_reject_an_invalid_status(scratch_database):
    assert alembic("upgrade", "head", dsn=scratch_database).returncode == 0
    engine = create_engine(scratch_database)
    try:
        with engine.begin() as connection:
            with pytest.raises(Exception):
                connection.execute(
                    text(
                        "INSERT INTO podcast_episode"
                        " (id, org_id, slug, title, hosting_mode, status, audio_object_key)"
                        " VALUES (gen_random_uuid(), gen_random_uuid(), 'x', 'x',"
                        " 'self_hosted', 'archived', 'k')"
                    )
                )
    finally:
        engine.dispose()


def test_request_log_reference_is_nulled_when_the_episode_is_removed(scratch_database):
    assert alembic("upgrade", "head", dsn=scratch_database).returncode == 0
    engine = create_engine(scratch_database)
    try:
        with engine.begin() as connection:
            episode_id = connection.execute(
                text(
                    "INSERT INTO podcast_episode"
                    " (id, org_id, slug, title, hosting_mode, status, audio_object_key)"
                    " VALUES (gen_random_uuid(), gen_random_uuid(), 'y', 'y',"
                    " 'self_hosted', 'published', 'k') RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO podcast_request_log"
                    " (episode_id, slug, ip_masked, status_code)"
                    " VALUES (:episode_id, 'y', '203.0.113.0/24', 302)"
                ),
                {"episode_id": episode_id},
            )
            connection.execute(
                text("DELETE FROM podcast_episode WHERE id = :id"), {"id": episode_id}
            )
        with engine.connect() as connection:
            remaining = connection.execute(
                text("SELECT episode_id, slug FROM podcast_request_log")
            ).mappings().one()
    finally:
        engine.dispose()
    assert remaining["episode_id"] is None
    assert remaining["slug"] == "y"
