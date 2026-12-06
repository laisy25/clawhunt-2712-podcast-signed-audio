"""HTTP endpoints for signed podcast audio."""
from __future__ import annotations

import datetime as dt
import time
import uuid

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .requestlog import anonymize_ip, client_ip, ip_scope_hash
from .service import EpisodeNotAvailable, PodcastService

router = APIRouter(tags=["podcast"])

STABLE_LINK_PREFIX = "/podcast/audio/"


class PlayUrlResponse(BaseModel):
    episode_id: str
    slug: str
    url: str = Field(description="Signature-protected object-storage URL")
    expires_at: dt.datetime = Field(description="UTC instant when the signature stops working")
    expires_in: int = Field(description="Seconds until expiry")
    hosting_mode: str = "self_hosted"
    content_type: str


def _not_found(message: str = "episode not found or not playable") -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": {"code": "episode_not_found", "message": message}})


def split_filename(filename: str) -> tuple[str, str]:
    """Split ``slug.ext``; anything malformed is reported as not found."""
    if not filename or filename != filename.strip() or "/" in filename or chr(92) in filename:
        raise EpisodeNotAvailable("malformed stable link")
    slug, dot, extension = filename.rpartition(".")
    if not dot or not slug or not extension:
        raise EpisodeNotAvailable("stable link needs slug.extension")
    if len(extension) > 8 or not extension.isalnum():
        raise EpisodeNotAvailable("unsupported extension")
    return slug, extension.lower()


def _rate_headers(decision, *, include_retry: bool) -> dict[str, str]:
    headers = {
        "X-RateLimit-Limit": str(decision.limit),
        "X-RateLimit-Remaining": str(decision.remaining),
        "X-RateLimit-Reset": str(decision.reset_in),
    }
    if include_retry:
        headers["Retry-After"] = str(decision.retry_after)
    return headers


@router.get(
    "/api/mini/podcast/episodes/{episode_id}/play-url",
    response_model=PlayUrlResponse,
    summary="Issue a 2-hour signed playback URL for one episode",
)
def get_play_url(
    episode_id: str,
    request: Request,
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
) -> PlayUrlResponse | JSONResponse:
    settings = request.app.state.settings
    moment = request.app.state.clock()
    org_id = None
    if x_org_id:
        try:
            org_id = uuid.UUID(x_org_id)
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={"detail": {"code": "invalid_org_id", "message": "X-Org-Id must be a UUID"}},
            )
    with request.app.state.session_factory() as session:
        service = PodcastService(session, request.app.state.presigner, settings)
        try:
            ticket = service.play_url(episode_id, org_id=org_id, now=moment)
        except EpisodeNotAvailable as exc:
            return _not_found(str(exc))
    return PlayUrlResponse(
        episode_id=ticket.episode_id,
        slug=ticket.slug,
        url=ticket.url,
        expires_at=ticket.expires_at,
        expires_in=ticket.expires_in,
        content_type=ticket.content_type,
    )


@router.get(
    "/podcast/audio/{filename}",
    summary="Stable public enclosure URL; 302 to a fresh 10-minute signed link",
    response_class=RedirectResponse,
    status_code=302,
)
def get_stable_audio(filename: str, request: Request):
    settings = request.app.state.settings
    started = time.monotonic()
    peer = request.client.host if request.client else None
    headers = dict(request.headers)
    ip = client_ip(headers, peer, trust_proxy=settings.trust_proxy)
    moment = request.app.state.clock()
    limit_key = ip_scope_hash(ip, settings.ip_hash_salt)
    decision = request.app.state.rate_limiter.consume(limit_key, now=moment)
    if not decision.allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": {
                    "code": "rate_limited",
                    "message": "too many requests for this IP, retry later",
                    "limit": decision.limit,
                    "window_seconds": 60,
                }
            },
            headers=_rate_headers(decision, include_retry=True),
        )

    user_agent = headers.get("user-agent", "")
    writer = request.app.state.request_logger
    masked = anonymize_ip(ip)
    try:
        slug, extension = split_filename(filename)
    except EpisodeNotAvailable:
        writer.record(slug=filename, status_code=404, ip_masked=masked, user_agent=user_agent)
        return _not_found("no audio published under that name")

    with request.app.state.session_factory() as session:
        service = PodcastService(session, request.app.state.presigner, settings)
        try:
            ticket = service.stable_link(slug, extension, now=moment)
        except EpisodeNotAvailable:
            writer.record(slug=slug, status_code=404, ip_masked=masked, user_agent=user_agent)
            return _not_found("no audio published under that name")

    writer.record(
        slug=ticket.slug,
        status_code=302,
        ip_masked=masked,
        user_agent=user_agent,
        episode_id=ticket.episode_id,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    response = RedirectResponse(ticket.url, status_code=302)
    response.headers["Content-Type"] = ticket.content_type
    response.headers["Cache-Control"] = "no-store"
    for key, value in _rate_headers(decision, include_retry=False).items():
        response.headers[key] = value
    return response
