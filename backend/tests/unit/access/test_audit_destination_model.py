"""Tests for audit destination model helpers."""

from __future__ import annotations

import pytest

from backend.models.audit.destinations import mask_secret

pytestmark = pytest.mark.unit


class TestMaskSecret:
    def test_empty(self):
        assert mask_secret("") == ""

    def test_short_secret_fully_masked(self):
        assert mask_secret("ab") == "**"
        assert mask_secret("abcd") == "****"

    def test_long_secret_shows_last_four(self):
        assert mask_secret("abcdefghij") == "******ghij"

    def test_very_long_secret_shows_last_four(self):
        secret = "x" * 60 + "1234"
        assert mask_secret(secret) == "*" * 60 + "1234"

    def test_exactly_five_chars_shows_last_four(self):
        assert mask_secret("abcde") == "*bcde"
