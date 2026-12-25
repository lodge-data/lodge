"""Tests for the shared config_coerce helpers."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.connectors.sources.config_coerce import (
    coerce_int,
    coerce_string_list,
    coerce_url_list,
    coerce_uuid,
)

pytestmark = pytest.mark.unit


class _DummyConfigError(ValueError):
    pass


# -----------------------------------------------------------------------------
# coerce_int
# -----------------------------------------------------------------------------


def test_coerce_int_returns_default_for_none() -> None:
    assert coerce_int(None, field="x", default=30, minimum=1, maximum=100) == 30


def test_coerce_int_accepts_valid_value() -> None:
    assert coerce_int(42, field="x", default=1, minimum=1, maximum=100) == 42


@pytest.mark.parametrize("bad", [True, False, "30", 30.0, [30], {"v": 30}])
def test_coerce_int_rejects_non_int(bad: Any) -> None:
    with pytest.raises(ValueError, match="must be an integer"):
        coerce_int(bad, field="x", default=1, minimum=1, maximum=100)


@pytest.mark.parametrize("bad", [0, 101])
def test_coerce_int_rejects_out_of_range(bad: int) -> None:
    with pytest.raises(ValueError, match="between"):
        coerce_int(bad, field="x", default=1, minimum=1, maximum=100)


def test_coerce_int_raises_supplied_error_class() -> None:
    with pytest.raises(_DummyConfigError, match="must be an integer"):
        coerce_int(
            "bad", field="x", default=1, minimum=1, maximum=10, error_class=_DummyConfigError
        )


# -----------------------------------------------------------------------------
# coerce_uuid
# -----------------------------------------------------------------------------


def test_coerce_uuid_accepts_uuid_object() -> None:
    u = uuid.uuid4()
    assert coerce_uuid(u, field="x") is u


def test_coerce_uuid_accepts_string_form() -> None:
    u = uuid.uuid4()
    assert coerce_uuid(str(u), field="x") == u


def test_coerce_uuid_strips_whitespace() -> None:
    u = uuid.uuid4()
    assert coerce_uuid(f"  {u}  ", field="x") == u


@pytest.mark.parametrize("bad", [None, "", "  ", 42, "not-a-uuid", "abc-def"])
def test_coerce_uuid_rejects_invalid(bad: Any) -> None:
    with pytest.raises(ValueError):
        coerce_uuid(bad, field="x")


def test_coerce_uuid_raises_supplied_error_class() -> None:
    with pytest.raises(_DummyConfigError):
        coerce_uuid("not-uuid", field="x", error_class=_DummyConfigError)


# -----------------------------------------------------------------------------
# coerce_string_list
# -----------------------------------------------------------------------------


def test_coerce_string_list_returns_cleaned_list() -> None:
    assert coerce_string_list(["one", "  two  ", "", "  ", "three"], field="x") == [
        "one",
        "two",
        "three",
    ]


def test_coerce_string_list_dedupes_preserving_first_seen_order() -> None:
    assert coerce_string_list(["a", "b", "a", "c", "b"], field="x") == ["a", "b", "c"]


def test_coerce_string_list_rejects_non_list() -> None:
    with pytest.raises(ValueError, match="must be a list"):
        coerce_string_list("not-a-list", field="x")


def test_coerce_string_list_rejects_non_string_entry() -> None:
    with pytest.raises(ValueError, match="non-string"):
        coerce_string_list(["ok", 42, "ok"], field="x")


def test_coerce_string_list_rejects_empty_by_default() -> None:
    with pytest.raises(ValueError, match="at least one"):
        coerce_string_list([], field="x")


def test_coerce_string_list_rejects_all_blank_by_default() -> None:
    with pytest.raises(ValueError, match="at least one"):
        coerce_string_list(["", "  ", "\t"], field="x")


def test_coerce_string_list_accepts_empty_when_allowed() -> None:
    assert coerce_string_list([], field="x", allow_empty=True) == []


def test_coerce_string_list_accepts_none_when_allow_empty() -> None:
    assert coerce_string_list(None, field="x", allow_empty=True) == []


def test_coerce_string_list_raises_supplied_error_class() -> None:
    with pytest.raises(_DummyConfigError):
        coerce_string_list("nope", field="x", error_class=_DummyConfigError)


# -----------------------------------------------------------------------------
# coerce_url_list
# -----------------------------------------------------------------------------


def test_coerce_url_list_accepts_http_and_https() -> None:
    assert coerce_url_list(["http://a.test/", "https://b.test/"], field="x") == [
        "http://a.test/",
        "https://b.test/",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://example.com/feed",
        "file:///etc/passwd",
        "//example.com/feed",
        "example.com/feed",
        "javascript:alert(1)",
    ],
)
def test_coerce_url_list_rejects_non_http(bad: str) -> None:
    with pytest.raises(ValueError, match="http"):
        coerce_url_list([bad], field="x")


def test_coerce_url_list_raises_supplied_error_class() -> None:
    with pytest.raises(_DummyConfigError):
        coerce_url_list(["ftp://x"], field="x", error_class=_DummyConfigError)
