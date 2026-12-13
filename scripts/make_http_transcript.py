"""Run the real service under uvicorn and record an HTTP transcript.

    python scripts/make_http_transcript.py --out evidence/http-transcript.txt
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.db import make_engine  # noqa: E402
from scripts.bootstrap_db import migrate, seed  # noqa: E402
from scripts.verify_presign import verify  # noqa: E402

lines: list[str] = []
checks: list[tuple[str, bool]] = []


def say(text_: str = "") -> None:
    lines.append(text_)
    print(text_)


def check(label: str, ok: bool, detail: str = "") -> None:
    checks.append((label, ok))
    say(f"[{'PASS' if ok else 'FAIL'}] {label}{(' -- ' + detail) if detail else ''}")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_health(base: str, deadline_seconds: float = 40.0) -> bool:
    started = time.time()
    with httpx.Client(trust_env=False, timeout=2.0) as client:
        while time.time() - started < deadline_seconds:
            try:
                if client.get(f"{base}/healthz").status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.4)
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "evidence" / "http-transcript.txt"))
    parser.add_argument("--dsn", default=None)
    args = parser.parse_args(argv)

    dsn = args.dsn or os.environ.get("PODCAST_DSN")
    if not dsn:
        parser.error("--dsn or PODCAST_DSN is required")
    os.environ["PODCAST_DSN"] = dsn
    os.environ.setdefault("PODCAST_TRUST_PROXY", "true")

    migrate(dsn)
    seed(dsn)
    engine = make_engine(dsn)
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM podcast_request_log"))
            connection.execute(text("DELETE FROM podcast_rate_limit_counter"))
        with engine.connect() as connection:
            ids = dict(
                connection.execute(
                    text("SELECT slug, id::text FROM podcast_episode")
                ).all()
            )
    finally:
        engine.dispose()
    published_id = ids["founder-ep-012"]
    offline_episode_id = ids["founder-ep-013"]

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["PODCAST_DSN"] = dsn
    log_path = ROOT / "evidence" / "uvicorn.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("w", encoding="utf-8", newline="\n")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    try:
        healthy = wait_for_health(base)
        say("podcast audio delivery - live HTTP transcript")
        say(f"generated_at: {dt.datetime.now(dt.timezone.utc).isoformat()}")
        say(f"server: uvicorn {base} (app.main:create_app --factory)")
        say(f"database: PostgreSQL {pg_version(dsn)}")
        say()
        check("service starts and /healthz answers", healthy)
        if not healthy:
            log_file.close()
            print(log_path.read_text(encoding="utf-8", errors="replace")[-2000:])
            return 1

        with httpx.Client(trust_env=False, timeout=15.0) as client:
            def show(label: str, response: httpx.Response, extra: str = "") -> None:
                say(f"{label}: HTTP {response.status_code}{('  ' + extra) if extra else ''}")

            play = client.get(f"{base}/api/mini/podcast/episodes/{published_id}/play-url")
            play_body = play.json()
            expires = parse_qs(urlsplit(play_body["url"]).query)["X-Amz-Expires"][0]
            show("1) play-url (published, self_hosted)", play,
                 f"expires_in={play_body['expires_in']} X-Amz-Expires={expires} "
                 f"content_type={play_body['content_type']}")
            check("play-url issues a 7200s link", play.status_code == 200 and expires == "7200")
            check(
                "play-url signature verifies",
                verify(play_body["url"], os.environ["PODCAST_S3_SECRET_ACCESS_KEY"])[
                    "signature_valid"
                ],
            )

            offline = client.get(
                f"{base}/api/mini/podcast/episodes/{offline_episode_id}/play-url"
            )
            show("2) play-url (offline episode)", offline)
            check("offline episode has no play-url", offline.status_code == 404)

            stable = client.get(
                f"{base}/podcast/audio/founder-ep-012.mp3",
                headers={"X-Forwarded-For": "198.51.100.23", "User-Agent": "AppleCoreMedia/1.0"},
                follow_redirects=False,
            )
            location = stable.headers.get("location", "")
            query = parse_qs(urlsplit(location).query) if location else {}
            show("3) stable link (published)", stable,
                 f"content-type={stable.headers.get('content-type')} "
                 f"cache-control={stable.headers.get('cache-control')} "
                 f"location X-Amz-Expires={query.get('X-Amz-Expires', ['-'])[0]}")
            check(
                "stable link 302s to a 600s signature",
                stable.status_code == 302 and query.get("X-Amz-Expires") == ["600"],
            )
            check(
                "stable link carries the audio Content-Type",
                stable.headers.get("content-type") == "audio/mpeg",
            )
            check(
                "redirect target signature verifies",
                verify(location, os.environ["PODCAST_S3_SECRET_ACCESS_KEY"])["signature_valid"],
            )

            say("   redirect target points straight at the private bucket "
                f"({urlsplit(location).netloc}{urlsplit(location).path}); the app never "
                "proxies audio bytes")
            bucket = os.environ["PODCAST_S3_BUCKET"]
            check(
                "redirect target is the private object, not an app route",
                urlsplit(location).path == f"/{bucket}/podcast/2026/founder-ep-012.mp3",
            )
            say("   (the signed request actually reaching a live object store is recorded in")
            say("    evidence/unsigned-access.txt, where the probe follows it for real)")

            offline_link = client.get(
                f"{base}/podcast/audio/founder-ep-013.mp3",
                headers={"X-Forwarded-For": "198.51.100.23"},
                follow_redirects=False,
            )
            show("4) stable link (offline episode)", offline_link)
            check("offline episode returns 404 immediately", offline_link.status_code == 404 and
                  "location" not in {key.lower() for key in offline_link.headers})

            deleted_link = client.get(
                f"{base}/podcast/audio/founder-ep-014.m4a",
                headers={"X-Forwarded-For": "198.51.100.23"},
                follow_redirects=False,
            )
            show("5) stable link (soft-deleted episode)", deleted_link)
            check("soft-deleted episode returns 404", deleted_link.status_code == 404)

            statuses = []
            for _ in range(57):
                statuses.append(
                    client.get(
                        f"{base}/podcast/audio/founder-ep-012.mp3",
                        headers={"X-Forwarded-For": "198.51.100.23"},
                        follow_redirects=False,
                    ).status_code
                )
            say(f"6) 57 further requests from 198.51.100.23: {sorted(set(statuses))} "
                f"({len(statuses)} requests)")
            check("requests 3-60 from the same IP are all 302", set(statuses) == {302})

            blocked = client.get(
                f"{base}/podcast/audio/founder-ep-012.mp3",
                headers={"X-Forwarded-For": "198.51.100.23"},
                follow_redirects=False,
            )
            show("7) 61st request from the same IP", blocked,
                 f"Retry-After={blocked.headers.get('retry-after')} "
                 f"X-RateLimit-Remaining={blocked.headers.get('x-ratelimit-remaining')}")
            check(
                "61st request in the minute is 429",
                blocked.status_code == 429 and blocked.json()["detail"]["code"] == "rate_limited",
            )

            other_ip = client.get(
                f"{base}/podcast/audio/founder-ep-012.mp3",
                headers={"X-Forwarded-For": "203.0.113.9"},
                follow_redirects=False,
            )
            show("8) same link from a different IP", other_ip)
            check("a different IP is not affected", other_ip.status_code == 302)

            missing = client.get(
                f"{base}/podcast/audio/no-such-episode.mp3",
                headers={"X-Forwarded-For": "203.0.113.10"},
                follow_redirects=False,
            )
            show("9) unknown slug", missing)
            check("unknown slug returns 404", missing.status_code == 404)

        engine = make_engine(dsn)
        try:
            with engine.connect() as connection:
                rows = connection.execute(
                    text(
                        "SELECT slug, status_code, ip_masked, user_agent, requested_at"
                        " FROM podcast_request_log ORDER BY id"
                    )
                ).all()
                counters = connection.execute(
                    text("SELECT sum(hits) FROM podcast_rate_limit_counter")
                ).scalar()
        finally:
            engine.dispose()
        say()
        say(f"request log rows: {len(rows)}  rate-limit hits recorded: {counters}")
        for row in rows[:3]:
            say(f"  log sample: slug={row.slug} status={row.status_code} "
                f"ip_masked={row.ip_masked} ua={row.user_agent!r} at={row.requested_at}")
        masked_ok = all(row.ip_masked.endswith("/24") or row.ip_masked.endswith("/48")
                        or row.ip_masked == "unknown" for row in rows)
        raw_leak = any("198.51.100.23" in " ".join(str(value) for value in row) for row in rows)
        check("every logged address is masked to /24 or /48", masked_ok)
        check("no raw client address is stored", not raw_leak)
        logged_302 = sum(1 for row in rows if row.status_code == 302)
        logged_404 = sum(1 for row in rows if row.status_code == 404)
        logged_429 = sum(1 for row in rows if row.status_code == 429)
        check(
            "302 and 404 requests are logged, 429 is not",
            len(rows) == 62 and logged_302 == 59 and logged_404 == 3 and logged_429 == 0,
            f"rows={len(rows)} 302={logged_302} 404={logged_404} 429={logged_429}",
        )
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        log_file.close()

    passed = sum(1 for _, ok in checks if ok)
    say()
    say(f"summary: {passed}/{len(checks)} checks passed")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    return 0 if passed == len(checks) else 1



def pg_version(dsn: str) -> str:
    engine = make_engine(dsn)
    try:
        with engine.connect() as connection:
            return connection.execute(text("SHOW server_version")).scalar()
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
