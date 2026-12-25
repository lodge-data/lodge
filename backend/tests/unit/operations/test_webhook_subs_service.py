"""Unit tests for the webhook-subscription pattern matcher + validators."""

from __future__ import annotations

import pytest

from backend.modules.webhooks.service import (
    InvalidPatternError,
    InvalidUrlError,
    _validate_patterns,
    _validate_url,
    verb_matches_patterns,
)

pytestmark = pytest.mark.unit


class TestVerbMatcher:
    @pytest.mark.parametrize(
        "verb,patterns,expected",
        [
            ("asset.archived", ["asset.archived"], True),
            ("asset.archived", ["asset.*"], True),
            ("asset.archived", ["*.archived"], True),
            ("asset.archived", ["project.*"], False),
            ("asset.archived", ["Asset.Archived"], False),  # case-sensitive
            ("asset.archived", ["asset.archived", "project.*"], True),
            ("asset.archived", [], False),
            ("", ["*"], False),  # empty verb
        ],
    )
    def test_matches(self, verb: str, patterns: list[str], expected: bool) -> None:
        assert verb_matches_patterns(verb, patterns) is expected


class TestUrlValidator:
    @pytest.mark.parametrize(
        "url",
        [
            "",
            "not-a-url",
            "ftp://example.com",
            "file:///etc/passwd",
            "http://",  # no host
            "https://foo.com\r\n",
            "http://foo.com/\x00injected",
            "a" * 3000,
        ],
    )
    def test_rejects(self, url: str) -> None:
        with pytest.raises(InvalidUrlError):
            _validate_url(url)

    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/hook",
            "http://localhost:8080/webhook",
            "https://zapier.com/path/segment?query=1",
        ],
    )
    def test_accepts(self, url: str) -> None:
        _validate_url(url)


class TestPatternValidator:
    @pytest.mark.parametrize(
        "patterns",
        [
            [],
            [""],
            ["x" * 500],
            ["asset.archived\n"],
            ["foo", 123],  # type: ignore[list-item]
            "asset.*",  # not a list
        ],
    )
    def test_rejects(self, patterns) -> None:
        with pytest.raises(InvalidPatternError):
            _validate_patterns(patterns)

    def test_accepts_non_empty_list_of_strings(self) -> None:
        _validate_patterns(["asset.archived", "project.*"])


class TestSsrfGuard:
    @pytest.mark.parametrize(
        "url",
        [
            # AWS metadata IP
            "http://169.254.169.254/latest/meta-data/",
            # RFC1918 ranges
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://192.168.1.1/",
            # Link-local
            "http://169.254.1.1/",
        ],
    )
    def test_rejects_private_and_link_local(self, url: str) -> None:
        with pytest.raises(InvalidUrlError, match="private|link"):
            _validate_url(url)


class TestSecretEncryption:
    def test_round_trip(self) -> None:
        from backend.modules.webhooks.service import decrypt_secret, encrypt_secret

        plaintext = "sentinel-sixteen-chars-at-minimum"
        ciphertext = encrypt_secret(plaintext)
        # The stored form must NOT contain the plaintext anywhere.
        assert plaintext not in ciphertext
        # Round-trip returns the original.
        assert decrypt_secret(ciphertext) == plaintext
