"""Tests for SQL identifier validation and quoting.

These helpers are the single bottleneck for every raw-SQL interpolation
in the codebase, so every attack vector we can think of gets a test.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.security.sql_safety import (
    PG_DATA_TABLE_RE,
    PG_IDENT_RE,
    build_data_table_name,
    escape_ilike,
    is_valid_data_table_name,
    quote_ident,
    validate_identifier,
)

pytestmark = pytest.mark.unit


class TestValidateIdentifier:
    @pytest.mark.parametrize(
        "value",
        [
            "documents",
            "chunk_embeddings",
            "_private",
            "a",
            "a1",
            "col_0",
            "x" * 63,  # exactly the Postgres NAMEDATALEN-1 limit
        ],
    )
    def test_accepts_safe_identifiers(self, value: str):
        assert validate_identifier(value) == value

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "1col",  # starts with digit
            "Col",  # uppercase
            "col name",  # space
            "col-name",  # hyphen
            'col"name',  # quote
            "col;DROP",  # semicolon + keyword
            "col--comment",
            "x" * 64,  # one past limit
            "col\x00null",  # null byte
        ],
    )
    def test_rejects_unsafe_identifiers(self, value: str):
        with pytest.raises(ValueError, match="Invalid identifier"):
            validate_identifier(value)

    def test_rejects_non_string(self):
        with pytest.raises(ValueError, match="Invalid identifier"):
            validate_identifier(123)  # type: ignore[arg-type]

    def test_rejects_none(self):
        with pytest.raises(ValueError, match="Invalid identifier"):
            validate_identifier(None)  # type: ignore[arg-type]

    def test_custom_label_in_error(self):
        with pytest.raises(ValueError, match="Invalid column name"):
            validate_identifier("bad-name", "column name")


class TestQuoteIdent:
    def test_wraps_in_double_quotes(self):
        assert quote_ident("foo") == '"foo"'

    def test_escapes_embedded_double_quotes(self):
        # Even though `validate_identifier` rejects these, `quote_ident`
        # provides defence-in-depth by doubling quotes.
        assert quote_ident('foo"bar') == '"foo""bar"'

    def test_empty_string_quoted_still_safe(self):
        assert quote_ident("") == '""'


class TestEscapeIlike:
    def test_escapes_like_wildcards_and_backslash(self):
        assert escape_ilike(r"a%b_c\d") == r"a\%b\_c\\d"

    def test_leaves_plain_text_unchanged(self):
        assert escape_ilike("plain text") == "plain text"


class TestIsValidDataTableName:
    @pytest.mark.parametrize(
        "name",
        [
            "data_abcd1234_foo",
            "data_00000000_a",
            "data_deadbeef_my_data_table",
            f"data_abcd1234_{'x' * 40}",  # at the 40-char safe-name cap
        ],
    )
    def test_accepts_valid(self, name: str):
        assert is_valid_data_table_name(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "",
            "documents",  # no prefix
            "DATA_abcd1234_foo",  # uppercase
            "data_ABCD1234_foo",  # uppercase hex
            "data_abcd123_foo",  # 7-char hex (short)
            "data_abcd12345_foo",  # 9-char hex (long)
            "data_abcd1234_",  # empty safe name
            f"data_abcd1234_{'x' * 41}",  # one past 40-char cap
            "data_abcd1234_foo; DROP TABLE users",  # injection attempt
            'data_abcd1234_foo"bar',  # quote
        ],
    )
    def test_rejects_invalid(self, name: str):
        assert is_valid_data_table_name(name) is False

    def test_rejects_non_string(self):
        assert is_valid_data_table_name(None) is False  # type: ignore[arg-type]
        assert is_valid_data_table_name(123) is False  # type: ignore[arg-type]


class TestBuildDataTableName:
    def test_produces_valid_name(self):
        project_id = uuid.UUID("12345678-1234-1234-1234-123456789abc")
        name = build_data_table_name(project_id, "My Grants Data")
        assert is_valid_data_table_name(name)
        assert name.startswith("data_12345678_")
        assert "my_grants_data" in name

    def test_strips_special_characters(self):
        project_id = uuid.uuid4()
        # Everything that isn't [a-z0-9_] gets scrubbed.
        name = build_data_table_name(project_id, "Hello; DROP TABLE users; --")
        assert is_valid_data_table_name(name)
        assert "drop" in name  # kept as literal text, but harmlessly quoted
        assert ";" not in name
        assert "-" not in name

    def test_handles_leading_digit(self):
        project_id = uuid.uuid4()
        name = build_data_table_name(project_id, "2024 results")
        assert is_valid_data_table_name(name)
        # The 40-char truncation is applied AFTER the col_ prefix, so
        # what matters is that the safe-name portion doesn't start with a digit.
        safe = name.split("_", 2)[2]
        assert not safe[0].isdigit()

    def test_truncates_long_display_name(self):
        project_id = uuid.uuid4()
        long_name = "a" * 200
        name = build_data_table_name(project_id, long_name)
        assert is_valid_data_table_name(name)
        # Total length must be <= 63 bytes (Postgres NAMEDATALEN - 1).
        assert len(name) <= 63

    def test_empty_display_name_still_valid(self):
        project_id = uuid.uuid4()
        name = build_data_table_name(project_id, "")
        # Should still produce a valid name (with the col_ fallback).
        assert is_valid_data_table_name(name)

    def test_injection_attempt_sanitized(self):
        project_id = uuid.uuid4()
        name = build_data_table_name(project_id, '"; DROP TABLE users; --')
        assert is_valid_data_table_name(name)
        assert '"' not in name


class TestRegexConsistency:
    """The three exported regexes must not contradict each other."""

    def test_data_table_name_is_also_a_valid_identifier(self):
        # Every string matching PG_DATA_TABLE_RE must also match PG_IDENT_RE,
        # otherwise the validators would reject table names we ourselves built.
        for display in ["foo", "grant_results", "my_data"]:
            name = build_data_table_name(uuid.uuid4(), display)
            assert PG_IDENT_RE.fullmatch(name) is not None
            assert PG_DATA_TABLE_RE.fullmatch(name) is not None
