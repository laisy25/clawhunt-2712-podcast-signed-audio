"""Engine / session helpers.

The service only speaks PostgreSQL 16; the DSN is normalised to the psycopg 3
driver so a plain ``postgresql://`` URL keeps working.
"""
from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def normalise_dsn(dsn: str) -> str:
    if dsn.startswith("postgresql+psycopg://") or dsn.startswith("postgresql+psycopg2://"):
        return dsn
    if dsn.startswith("postgresql://"):
        return "postgresql+psycopg://" + dsn[len("postgresql://") :]
    raise ValueError("only PostgreSQL DSNs are supported, got a non-postgres URL")


def make_engine(dsn: str, *, echo: bool = False, pool_size: int = 5) -> Engine:
    return create_engine(
        normalise_dsn(dsn),
        echo=echo,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=pool_size,
        future=True,
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
