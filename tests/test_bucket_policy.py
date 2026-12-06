"""The private-bucket policy example must actually forbid unsigned reads."""
from __future__ import annotations

import pytest

from scripts.render_bucket_policy import (
    load_block_public_access,
    load_policy,
    render,
)


def _statements() -> list[dict]:
    return load_policy()["Statement"]


def test_policy_is_a_versioned_document():
    policy = load_policy()
    assert policy["Version"] == "2012-10-17"
    assert isinstance(policy["Statement"], list) and policy["Statement"]


def test_no_statement_grants_public_read():
    for statement in _statements():
        if statement["Effect"] != "Allow":
            continue
        principal = statement.get("Principal")
        assert principal != "*", f"{statement['Sid']} allows everyone"
        if isinstance(principal, dict):
            assert "*" not in str(principal.get("AWS", ""))


def test_unsigned_object_reads_are_denied_by_a_principal_wildcard_deny():
    denies = [s for s in _statements() if s["Effect"] == "Deny" and s.get("Principal") == "*"]
    assert denies, "a Deny with Principal * is required to override any accidental ACL"
    read_denies = [
        s for s in denies if any(action in ("s3:GetObject", "s3:GetObjectVersion")
                                 for action in _actions(s))
    ]
    assert read_denies


def test_read_deny_requires_a_sigv4_query_signature():
    read_denies = [
        s
        for s in _statements()
        if s["Effect"] == "Deny"
        and any(action in ("s3:GetObject", "s3:GetObjectVersion") for action in _actions(s))
        and "StringNotEquals" in s.get("Condition", {})
    ]
    assert read_denies
    conditions = [s["Condition"]["StringNotEquals"] for s in read_denies]
    assert any(c.get("s3:signatureversion") == "AWS4-HMAC-SHA256" for c in conditions)


def test_plaintext_transport_is_denied():
    tls_denies = [
        s for s in _statements()
        if s["Effect"] == "Deny"
        and s.get("Condition", {}).get("Bool", {}).get("aws:SecureTransport") == "false"
    ]
    assert tls_denies


def test_public_acl_grants_are_denied():
    acl_denies = [
        s for s in _statements()
        if s["Effect"] == "Deny"
        and any(action in ("s3:PutBucketAcl", "s3:PutObjectAcl") for action in _actions(s))
    ]
    assert acl_denies
    values = acl_denies[0]["Condition"]["StringLike"]["s3:x-amz-acl"]
    assert "public-read" in values


def test_resource_scope_is_the_audio_prefix_not_the_whole_bucket():
    for statement in _statements():
        if statement["Effect"] != "Allow":
            continue
        for resource in _resources(statement):
            assert resource.endswith("/podcast/*"), resource


def test_placeholders_are_rendered_for_a_real_bucket():
    rendered = render(load_policy(), bucket="memberspace-podcast-prod", account_id="111122223333")
    body = str(rendered)
    assert "__BUCKET__" not in body
    assert "__ACCOUNT_ID__" not in body
    assert "arn:aws:s3:::memberspace-podcast-prod/podcast/*" in body
    assert "arn:aws:iam::111122223333:role/podcast-audio-app" in body


def test_renderer_rejects_a_bad_bucket_or_account():
    with pytest.raises(ValueError):
        render(load_policy(), bucket="Bad Bucket", account_id="111122223333")
    with pytest.raises(ValueError):
        render(load_policy(), bucket="good-bucket", account_id="123")


def test_block_public_access_enables_every_switch():
    settings = load_block_public_access()
    assert settings == {
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True,
    }


def _actions(statement: dict) -> list[str]:
    action = statement.get("Action", [])
    return [action] if isinstance(action, str) else list(action)


def _resources(statement: dict) -> list[str]:
    resource = statement.get("Resource", [])
    return [resource] if isinstance(resource, str) else list(resource)
