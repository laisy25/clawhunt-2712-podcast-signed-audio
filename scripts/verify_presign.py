"""Independent verifier for an S3 SigV4 *query* (presigned) URL.

This deliberately does not call boto3: it re-derives the canonical request from
the URL and recomputes the HMAC chain, so a test can prove that the link we
hand out is a valid SigV4 presigned URL and that every query parameter is bound
to the signature.

    python scripts/verify_presign.py --url "<presigned url>" --secret-key "$KEY"
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import sys
from urllib.parse import parse_qsl, quote, urlsplit

ALGORITHM = "AWS4-HMAC-SHA256"
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"


class PresignVerificationError(ValueError):
    pass


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _uri_encode(value: str) -> str:
    return quote(value, safe="-_.~")


def parse_presigned(url: str) -> dict:
    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    signature = params.pop("X-Amz-Signature", None)
    for required in ("X-Amz-Algorithm", "X-Amz-Credential", "X-Amz-Date", "X-Amz-Expires"):
        if required not in params:
            raise PresignVerificationError(f"missing query parameter {required}")
    if not signature:
        raise PresignVerificationError("missing X-Amz-Signature")
    if params["X-Amz-Algorithm"] != ALGORITHM:
        raise PresignVerificationError(f"unexpected algorithm {params['X-Amz-Algorithm']!r}")
    credential = params["X-Amz-Credential"]
    if "/" not in credential:
        raise PresignVerificationError("malformed X-Amz-Credential")
    access_key_id, scope = credential.split("/", 1)
    segments = scope.split("/")
    if len(segments) != 4:
        raise PresignVerificationError("malformed credential scope")
    path = parts.path or "/"
    segments_path = path.lstrip("/").split("/", 1)
    return {
        "host": parts.netloc,
        "path": path,
        "bucket": segments_path[0] if segments_path and segments_path[0] else None,
        "key": segments_path[1] if len(segments_path) > 1 else "",
        "query": params,
        "signature": signature,
        "access_key_id": access_key_id,
        "scope": scope,
        "date_scope": segments[0],
        "region": segments[1],
        "service": segments[2],
        "signed_headers": params.get("X-Amz-SignedHeaders", "host"),
        "issued_at": dt.datetime.strptime(params["X-Amz-Date"], "%Y%m%dT%H%M%SZ").replace(
            tzinfo=dt.timezone.utc
        ),
        "expires_in": int(params["X-Amz-Expires"]),
    }


def canonical_request(url: str) -> str:
    parsed = parse_presigned(url)
    canonical_query = "&".join(
        f"{_uri_encode(key)}={_uri_encode(value)}"
        for key, value in sorted(parsed["query"].items())
    )
    canonical_headers = "host:" + parsed["host"] + "\n"
    return "\n".join(
        [
            "GET",
            parsed["path"],
            canonical_query,
            canonical_headers,
            parsed["signed_headers"],
            UNSIGNED_PAYLOAD,
        ]
    )


def expected_signature(url: str, secret_key: str) -> str:
    parsed = parse_presigned(url)
    request = canonical_request(url)
    string_to_sign = "\n".join(
        [
            ALGORITHM,
            parsed["query"]["X-Amz-Date"],
            parsed["scope"],
            hashlib.sha256(request.encode("utf-8")).hexdigest(),
        ]
    )
    key = _hmac(("AWS4" + secret_key).encode("utf-8"), parsed["date_scope"])
    key = _hmac(key, parsed["region"])
    key = _hmac(key, parsed["service"])
    key = _hmac(key, "aws4_request")
    return hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()


def verify(
    url: str, secret_key: str, *, now: dt.datetime | None = None
) -> dict:
    parsed = parse_presigned(url)
    recomputed = expected_signature(url, secret_key)
    moment = now or dt.datetime.now(dt.timezone.utc)
    expires_at = parsed["issued_at"] + dt.timedelta(seconds=parsed["expires_in"])
    return {
        "signature_valid": hmac.compare_digest(recomputed, parsed["signature"]),
        "bucket": parsed["bucket"],
        "key": parsed["key"],
        "expires_in": parsed["expires_in"],
        "issued_at": parsed["issued_at"].isoformat(),
        "expires_at": expires_at.isoformat(),
        "expired": expires_at <= moment,
        "region": parsed["region"],
        "scope": parsed["scope"],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--secret-key", required=True, help="AWS secret access key (or fake test key)")
    args = parser.parse_args(argv)
    try:
        result = verify(args.url, args.secret_key)
    except PresignVerificationError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["signature_valid"] and not result["expired"] else 1


if __name__ == "__main__":
    sys.exit(main())
