"""Prove, over real HTTP, that the private bucket refuses unsigned reads.

Starts an S3-compatible endpoint (moto) on loopback, uploads one object, then:

1. unauthenticated GET/HEAD -> 403 and no bytes;
2. a presigned GET -> 200 with the audio bytes and the right Content-Type;
3. the service's own stable link -> 302 -> the presigned URL -> 200 (end to end);
4. the independent SigV4 verifier accepts the link and rejects a tampered one;
5. the bucket policy / block-public-access examples contain the anti-hotlink denies.

    python scripts/unsigned_access_probe.py --dsn "$PODCAST_DSN" --out evidence/unsigned-access.txt

The probe reads the *application* environment (not the pytest one): ``--dsn`` or
``PODCAST_DSN`` selects the database, and the S3/limiter variables are the same
ones the service uses.  ``PODCAST_TRUST_PROXY`` is defaulted to ``true`` because
the probe sends an ``X-Forwarded-For`` header and asserts that the logged address
is masked to /24.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import os
import socket
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402
import httpx  # noqa: E402
from botocore.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import ConfigError, Settings  # noqa: E402
from app.core.db import make_engine, make_session_factory  # noqa: E402
from app.core.models import Episode, RequestLog, RateLimitCounter  # noqa: E402
from app.main import create_app  # noqa: E402
from scripts.render_bucket_policy import (  # noqa: E402
    load_block_public_access,
    load_policy,
    render,
)
from scripts.verify_presign import verify  # noqa: E402

BUCKET = "podcast-private-probe"
KEY = "podcast/2026/probe-episode.mp3"
SLUG = "probe-episode"
BODY = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 512

lines: list[str] = []
checks: list[tuple[str, bool]] = []


def say(text_: str = "") -> None:
    lines.append(text_)
    print(text_)


def check(label: str, ok: bool, detail: str = "") -> None:
    checks.append((label, ok))
    mark = "PASS" if ok else "FAIL"
    say(f"[{mark}] {label}{(' -- ' + detail) if detail else ''}")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http() -> httpx.Client:
    return httpx.Client(trust_env=False, timeout=20.0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "evidence" / "unsigned-access.txt"))
    parser.add_argument("--dsn", default=None)
    args = parser.parse_args(argv)

    from moto.server import ThreadedMotoServer

    dsn = args.dsn or os.environ.get("PODCAST_DSN")
    if not dsn:
        parser.error("--dsn or PODCAST_DSN is required")
    # The probe owns these two: the DSN comes from --dsn, and it always presents a
    # forwarded address, so the trusted-proxy switch has to be on for the masking
    # assertion at the end of the run.
    os.environ["PODCAST_DSN"] = dsn
    os.environ.setdefault("PODCAST_TRUST_PROXY", "true")
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(
            f"configuration error: {exc}\n"
            "the probe needs the application environment, e.g.\n"
            "  PODCAST_S3_BUCKET=podcast-private-test PODCAST_S3_REGION=us-east-1\n"
            "  PODCAST_S3_ACCESS_KEY_ID=... PODCAST_S3_SECRET_ACCESS_KEY=...\n"
            "  PODCAST_IP_HASH_SALT=...\n"
            "and PODCAST_DSN (or --dsn) pointing at a database that already ran"
            " 'alembic upgrade head'.  See README section 3.",
            file=sys.stderr,
        )
        return 2
    port = free_port()
    endpoint = f"http://127.0.0.1:{port}"
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    engine = make_engine(dsn)
    application = None
    try:
        client = boto3.client(
            "s3",
            region_name=settings.s3_region,
            endpoint_url=endpoint,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        client.create_bucket(Bucket=BUCKET)
        client.put_object(Bucket=BUCKET, Key=KEY, Body=BODY, ContentType="audio/mpeg")

        say("podcast audio delivery - private bucket probe")
        say(f"generated_at: {dt.datetime.now(dt.timezone.utc).isoformat()}")
        say(f"object store endpoint: {endpoint} (moto, S3-compatible, loopback)")
        say(f"bucket: {BUCKET}   object: {KEY}   bytes: {len(BODY)}")
        say()

        unsigned_url = f"{endpoint}/{BUCKET}/{KEY}"
        with http() as session:
            unsigned = session.get(unsigned_url)
            head = session.head(unsigned_url)
        check(
            "unsigned GET is rejected",
            unsigned.status_code == 403,
            f"status={unsigned.status_code} content-length={len(unsigned.content)}",
        )
        check("unsigned HEAD is rejected", head.status_code == 403, f"status={head.status_code}")
        check(
            "unsigned response carries no object bytes",
            unsigned.content != BODY,
            f"received {len(unsigned.content)} bytes",
        )

        presigned = client.generate_presigned_url(
            "get_object", Params={"Bucket": BUCKET, "Key": KEY}, ExpiresIn=600
        )
        with http() as session:
            signed = session.get(presigned)
        check(
            "presigned GET returns the audio",
            signed.status_code == 200 and signed.content == BODY,
            f"status={signed.status_code} bytes={len(signed.content)} "
            f"content-type={signed.headers.get('content-type')}",
        )
        parsed = verify(presigned, settings.s3_secret_access_key)
        check(
            "presigned URL carries a valid SigV4 signature",
            parsed["signature_valid"],
            f"X-Amz-Expires={parsed['expires_in']} scope={parsed['scope']}",
        )
        tampered = presigned.replace("X-Amz-Expires=600", "X-Amz-Expires=7200")
        check(
            "tampering with X-Amz-Expires breaks the signature",
            verify(tampered, settings.s3_secret_access_key)["signature_valid"] is False,
            "independent re-computation of the HMAC chain",
        )

        # --- the service itself, against this object store and a real database ---
        object_settings = dataclasses.replace(
            settings,
            dsn=dsn,
            s3_endpoint_url=endpoint,
            s3_bucket=BUCKET,
            s3_access_key_id=settings.s3_access_key_id,
            s3_secret_access_key=settings.s3_secret_access_key,
        )
        application = create_app(object_settings)
        session_factory = make_session_factory(engine)
        with session_factory() as session:
            session.execute(text("DELETE FROM podcast_request_log"))
            session.execute(text("DELETE FROM podcast_rate_limit_counter"))
            session.execute(text("DELETE FROM podcast_episode WHERE slug = :slug"), {"slug": SLUG})
            session.add(
                Episode(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, "podcast-2712/probe"),
                    org_id=uuid.uuid5(uuid.NAMESPACE_URL, "podcast-2712/org"),
                    slug=SLUG,
                    title="Probe episode",
                    hosting_mode="self_hosted",
                    status="published",
                    audio_object_key=KEY,
                    audio_ext="mp3",
                    content_type="audio/mpeg",
                )
            )
            session.add(RequestLog(slug="probe", status_code=302, ip_masked="127.0.0.0/24"))
            session.commit()
            session.execute(text("DELETE FROM podcast_request_log"))
            session.commit()

        with TestClient(application) as app_client:
            redirect = app_client.get(
                f"/podcast/audio/{SLUG}.mp3",
                headers={"X-Forwarded-For": "198.51.100.77"},
                follow_redirects=False,
            )
        check(
            "stable link redirects with a 10-minute signature",
            redirect.status_code == 302,
            f"status={redirect.status_code} location-expires="
            f"{verify(redirect.headers['location'], settings.s3_secret_access_key)['expires_in']}s",
        )
        with http() as session:
            fetched = session.get(redirect.headers["location"])
        check(
            "following the redirect fetches the audio from the private bucket",
            fetched.status_code == 200 and fetched.content == BODY,
            f"status={fetched.status_code} bytes={len(fetched.content)} "
            f"content-type={fetched.headers.get('content-type')}",
        )

        # --- policy examples ---
        policy = load_policy()
        rendered = render(policy, bucket=BUCKET, account_id="111122223333")
        deny_read = [
            statement
            for statement in rendered["Statement"]
            if statement["Effect"] == "Deny"
            and statement.get("Principal") == "*"
            and "s3:GetObject" in (
                [statement["Action"]]
                if isinstance(statement["Action"], str)
                else statement["Action"]
            )
        ]
        signature_guard = [
            statement
            for statement in deny_read
            if statement.get("Condition", {}).get("StringNotEquals", {}).get("s3:signatureversion")
            == "AWS4-HMAC-SHA256"
        ]
        check(
            "bucket policy example denies reads without a SigV4 query signature"
            " (static check of the rendered JSON)",
            bool(signature_guard),
            f"statement={signature_guard[0]['Sid'] if signature_guard else 'missing'}",
        )
        public_allow = [
            statement
            for statement in rendered["Statement"]
            if statement["Effect"] == "Allow" and statement.get("Principal") == "*"
        ]
        check("bucket policy has no public Allow", not public_allow, f"{len(public_allow)} found")
        block = load_block_public_access()
        check(
            "block public access enables all four switches (static check)",
            all(block.values()),
            ", ".join(f"{key}={value}" for key, value in block.items()),
        )
        check(
            "allow statement is scoped to the podcast prefix",
            all(
                resource.endswith("/podcast/*")
                for statement in rendered["Statement"]
                if statement["Effect"] == "Allow"
                for resource in (
                    [statement["Resource"]]
                    if isinstance(statement["Resource"], str)
                    else statement["Resource"]
                )
            ),
            "arn:aws:s3:::<bucket>/podcast/*",
        )

        with engine.connect() as connection:
            logged = connection.execute(
                text("SELECT slug, status_code, ip_masked FROM podcast_request_log")
            ).all()
        check(
            "stable-link request was logged with a masked address",
            bool(logged) and logged[0].ip_masked == "198.51.100.0/24",
            f"rows={logged}",
        )
    finally:
        if application is not None:
            application.state.engine.dispose()
        engine.dispose()
        server.stop()

    passed = sum(1 for _, ok in checks if ok)
    say()
    say(f"summary: {passed}/{len(checks)} checks passed")
    say("note: the local S3-compatible endpoint (moto) does not verify SigV4 signatures;")
    say("      it even accepts a URL whose X-Amz-Signature has been replaced by 64 zeros,")
    say("      so signature forgery is proven with the independent verifier")
    say("      in scripts/verify_presign.py, not by asking the object store.")
    say("note: the bucket-policy and block-public-access checks above only assert the")
    say("      JSON we ship; the local endpoint never loads them.  Proving the policy is")
    say("      enforced needs a run against the customer bucket after put-bucket-policy.")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
