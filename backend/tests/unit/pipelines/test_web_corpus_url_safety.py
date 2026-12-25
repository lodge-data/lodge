from __future__ import annotations

import pytest

from backend.modules.web_corpus.url import canonicalize_url
from backend.modules.web_corpus.url_safety import public_fetch_target_allowed

pytestmark = pytest.mark.unit


def test_public_fetch_target_rejects_loopback_literal() -> None:
    allowed, reason = public_fetch_target_allowed(canonicalize_url("http://127.0.0.1/"))

    assert allowed is False
    assert reason == "private_address"


def test_public_fetch_target_rejects_metadata_hostname() -> None:
    allowed, reason = public_fetch_target_allowed(
        canonicalize_url("http://metadata.google.internal/")
    )

    assert allowed is False
    assert reason == "metadata_service_hostname"


def test_public_fetch_target_rejects_hostname_resolving_private() -> None:
    allowed, reason = public_fetch_target_allowed(
        canonicalize_url("https://example.test/"),
        resolver=lambda host: ["10.0.0.5"],
    )

    assert allowed is False
    assert reason == "private_address"


def test_public_fetch_target_accepts_hostname_resolving_public() -> None:
    allowed, reason = public_fetch_target_allowed(
        canonicalize_url("https://example.test/"),
        resolver=lambda host: ["93.184.216.34"],
    )

    assert allowed is True
    assert reason == "ok"
