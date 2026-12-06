"""Render deploy/bucket-policy-private.json for a concrete bucket.

    python scripts/render_bucket_policy.py --bucket memberspace-podcast-prod \
        --account-id 111122223333 --out /tmp/podcast-bucket-policy.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "deploy" / "bucket-policy-private.json"
BLOCK_PUBLIC_ACCESS_PATH = ROOT / "deploy" / "block-public-access.json"

BUCKET_PLACEHOLDER = "__BUCKET__"
ACCOUNT_PLACEHOLDER = "__ACCOUNT_ID__"
BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]$")


def load_policy() -> dict:
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


def load_block_public_access() -> dict:
    return json.loads(BLOCK_PUBLIC_ACCESS_PATH.read_text(encoding="utf-8"))


def render(policy: dict, *, bucket: str, account_id: str) -> dict:
    if not BUCKET_PATTERN.match(bucket):
        raise ValueError(f"invalid bucket name {bucket!r}")
    if not re.fullmatch(r"\d{12}", str(account_id)):
        raise ValueError("account id must be 12 digits")
    body = json.dumps(policy)
    body = body.replace(BUCKET_PLACEHOLDER, bucket).replace(ACCOUNT_PLACEHOLDER, str(account_id))
    return json.loads(body)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    rendered = render(load_policy(), bucket=args.bucket, account_id=args.account_id)
    text = json.dumps(rendered, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
