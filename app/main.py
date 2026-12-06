"""FastAPI application factory.

All wiring is explicit so tests can replace the object-storage signer, the rate
limiter or the log writer without touching module globals.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from .core.config import Settings
from .core.db import make_engine, make_session_factory
from .podcast.ratelimit import build_rate_limiter
from .podcast.requestlog import RequestLogWriter
from .podcast.router import router
from .storage.presign import ObjectStoragePresigner, utcnow

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    presigner=None,
    rate_limiter=None,
    request_logger=None,
    clock=None,
) -> FastAPI:
    resolved = settings or Settings.from_env()
    engine = make_engine(resolved.dsn)
    session_factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info(
            "podcast audio service ready",
            extra={
                "bucket": resolved.s3_bucket,
                "play_url_ttl": resolved.play_url_ttl_seconds,
                "stable_ttl": resolved.stable_link_ttl_seconds,
                "rate_limit": resolved.rate_limit_per_minute,
                "rate_limit_backend": resolved.rate_limit_backend,
            },
        )
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Memberspace podcast audio delivery",
        version="1.0.0",
        description=(
            "Signed playback links for the mini program, plus a stable RSS "
            "enclosure URL that redirects to a freshly signed, short-lived link."
        ),
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.presigner = presigner or ObjectStoragePresigner(resolved)
    app.state.rate_limiter = rate_limiter or build_rate_limiter(resolved, session_factory)
    app.state.clock = clock or utcnow
    app.state.request_logger = request_logger or RequestLogWriter(
        session_factory, enabled=resolved.request_log_enabled
    )
    app.include_router(router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok"}

    return app

