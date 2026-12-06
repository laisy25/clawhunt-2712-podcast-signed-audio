"""Delivery hygiene: docs, no overseas analytics SDK, no committed secrets."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_SDKS = [
    "segment",
    "mixpanel",
    "amplitude",
    "posthog",
    "fullstory",
    "hotjar",
    "bugsnag",
    "sentry-sdk",
    "datadog",
    "google-analytics",
    "firebase",
]


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_requirements_do_not_pull_in_an_overseas_analytics_sdk():
    requirements = _read("requirements.txt").lower()
    for name in FORBIDDEN_SDKS:
        assert name not in requirements, f"{name} must not be a dependency"


def test_repository_contains_no_aws_credentials():
    pattern = re.compile(r"AKIA[0-9A-Z]{16}")
    offenders = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or ".git" in path.parts or "evidence" in path.parts:
            continue
        if path.suffix in {".pyc", ".png", ".jpg", ".zip"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if pattern.search(text):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_readme_documents_the_residual_risk_window():
    readme = _read("README.md")
    assert "残余风险" in readme
    assert "2 小时" in readme
    assert "签名链接" in readme


def test_readme_documents_how_to_run_and_test():
    readme = _read("README.md")
    assert "pytest" in readme
    assert "alembic upgrade head" in readme
    assert "uvicorn" in readme


def test_readme_lists_every_environment_variable():
    readme = _read("README.md")
    for name in [
        "PODCAST_DSN",
        "PODCAST_S3_BUCKET",
        "PODCAST_S3_REGION",
        "PODCAST_S3_ACCESS_KEY_ID",
        "PODCAST_S3_SECRET_ACCESS_KEY",
        "PODCAST_PLAY_URL_TTL_SECONDS",
        "PODCAST_STABLE_LINK_TTL_SECONDS",
        "PODCAST_RATE_LIMIT_PER_MINUTE",
        "PODCAST_RATE_LIMIT_BACKEND",
        "PODCAST_IP_HASH_SALT",
        "PODCAST_TRUST_PROXY",
    ]:
        assert name in readme, name


def test_readme_documents_the_integration_points():
    readme = _read("README.md")
    assert "对接" in readme
    assert "IAM" in readme or "登录态" in readme


def test_readme_documents_the_ip_masking_rule():
    readme = _read("README.md")
    assert "/24" in readme
    assert "/48" in readme


def test_no_customer_name_in_delivery():
    markers = ["会员空间平台有限公司", "客户名称：", "上海某某实业有限公司"]
    for path in ROOT.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for marker in markers:
            assert marker not in text, f"{path} mentions {marker}"
