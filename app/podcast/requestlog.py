"""Request logging for the public stable link.

The log exists to *estimate* external listening volume, so it stores the time,
the slug, the masked client IP (first three IPv4 octets / first three IPv6
hextets) and the User-Agent.  A raw client address is never persisted, and a
failed log write must never turn a redirect into a 5xx.
"""
from __future__ import annotations

import ipaddress
import logging
import uuid
from collections.abc import Mapping

from sqlalchemy.orm import Session, sessionmaker

from ..core.models import RequestLog

logger = logging.getLogger(__name__)

UNKNOWN_IP = "unknown"
MAX_USER_AGENT = 512


def anonymize_ip(raw: str | None) -> str:
    """Return the /24 (IPv4) or /48 (IPv6) network containing ``raw``."""
    if raw is None:
        return UNKNOWN_IP
    value = raw.strip().strip(",")
    if not value:
        return UNKNOWN_IP
    if value.startswith("[") and "]" in value:
        value = value[1 : value.index("]")]
    if "%" in value:  # link-local scope id
        value = value.split("%", 1)[0]
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return UNKNOWN_IP
    prefix = 24 if address.version == 4 else 48
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


def client_ip(
    headers: Mapping[str, str], peer: str | None, *, trust_proxy: bool
) -> str:
    """Resolve the caller address.

    ``X-Forwarded-For`` is only honoured when the deployment says a trusted
    reverse proxy sets it; otherwise any client could pick its own rate limit
    bucket by sending a header.
    """
    if trust_proxy:
        forwarded = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
        real_ip = headers.get("x-real-ip") or headers.get("X-Real-IP")
        if real_ip:
            return real_ip.strip()
    return (peer or "").strip() or UNKNOWN_IP


def ip_scope_hash(ip: str, salt: str) -> str:
    import hashlib

    digest = hashlib.sha256(f"{salt}|{ip}".encode("utf-8")).hexdigest()
    return digest[:32]


class RequestLogWriter:
    """Best-effort writer; failures are swallowed and logged at WARNING."""

    def __init__(self, session_factory: sessionmaker[Session], *, enabled: bool = True) -> None:
        self._session_factory = session_factory
        self._enabled = enabled

    @property
    def enabled(self) -> bool:
        return self._enabled

    def record(
        self,
        *,
        slug: str,
        status_code: int,
        ip_masked: str,
        user_agent: str = "",
        episode_id: uuid.UUID | str | None = None,
        org_id: uuid.UUID | str | None = None,
        site_id: uuid.UUID | str | None = None,
        duration_ms: int | None = None,
    ) -> bool:
        if not self._enabled:
            return False
        try:
            with self._session_factory() as session:
                session.add(
                    RequestLog(
                        slug=(slug or "")[:120],
                        status_code=int(status_code),
                        ip_masked=ip_masked[:64],
                        user_agent=(user_agent or "")[:MAX_USER_AGENT],
                        episode_id=_as_uuid(episode_id),
                        org_id=_as_uuid(org_id),
                        site_id=_as_uuid(site_id),
                        duration_ms=duration_ms,
                    )
                )
                session.commit()
            return True
        except Exception:  # noqa: BLE001 - logging must never break delivery
            logger.warning("failed to write podcast request log", exc_info=True)
            return False


def _as_uuid(value: uuid.UUID | str | None) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
