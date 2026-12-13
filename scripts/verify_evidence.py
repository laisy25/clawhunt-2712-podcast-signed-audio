"""Check that every piece of evidence is present and internally consistent.

    python scripts/verify_evidence.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def read(name: str) -> str:
    path = EVIDENCE / name
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def main() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        checks.append((label, ok, detail))

    tests = read("tests.txt")
    passed = re.search(r"(\d+) passed", tests)
    check(
        "tests.txt: full pytest run, no failures",
        bool(passed) and " failed" not in tests.lower(),
        f"{passed.group(0) if passed else 'no summary'}",
    )
    check("tests.txt: covers the real database and object store",
          "test_migration.py" in tests and "test_unsigned_bucket_access.py" in tests)

    unsigned = read("unsigned-access.txt")
    check("unsigned-access.txt: unsigned read rejected",
          "unsigned GET is rejected" in unsigned and "403" in unsigned)
    check("unsigned-access.txt: all probe checks passed",
          "13/13 checks passed" in unsigned)
    check("unsigned-access.txt: presigned read returns audio",
          "presigned GET returns the audio" in unsigned and "200" in unsigned)

    transcript = read("http-transcript.txt")
    check("http-transcript.txt: live uvicorn run",
          "uvicorn" in transcript and "PostgreSQL 16" in transcript)
    check("http-transcript.txt: offline episode is 404",
          "offline episode returns 404 immediately" in transcript)
    check("http-transcript.txt: 61st request is 429",
          "61st request in the minute is 429" in transcript)
    check("http-transcript.txt: redirect signature is 600s",
          "X-Amz-Expires=600" in transcript)
    check("http-transcript.txt: all live checks passed",
          "17/17 checks passed" in transcript)

    pg = read("pg-version.txt")
    check("pg-version.txt: PostgreSQL 16 recorded", "PostgreSQL 16" in pg)

    migration = read("migration.txt")
    check("migration.txt: revision 2712a1 applied and rolled back",
          "2712a1" in migration and "downgrade" in migration.lower())

    policy_path = ROOT / "deploy" / "bucket-policy-private.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    denies = [
        s for s in policy["Statement"]
        if s["Effect"] == "Deny"
        and s.get("Condition", {}).get("StringNotEquals", {}).get("s3:signatureversion")
        == "AWS4-HMAC-SHA256"
    ]
    check("deploy/bucket-policy-private.json: signed-url-only read deny", bool(denies))
    block = json.loads((ROOT / "deploy" / "block-public-access.json").read_text(encoding="utf-8"))
    check("deploy/block-public-access.json: four switches on", all(block.values()))

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    check("README: residual risk of already-issued links", "残余风险" in readme and "2 小时" in readme)
    check("README: run and test instructions", "python -m pytest" in readme and "alembic upgrade head" in readme)

    passed_count = sum(1 for _, ok, _ in checks if ok)
    print("evidence verification")
    for label, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}{(' -- ' + detail) if detail else ''}")
    print(f"\n{passed_count}/{len(checks)} evidence checks passed")
    return 0 if passed_count == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
