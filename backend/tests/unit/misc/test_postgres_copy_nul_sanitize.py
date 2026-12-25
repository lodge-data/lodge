"""Postgres cannot store a NUL, so COPY must drop it rather than escape it.

The archive corpus is OCR'd scans with Cyrillic and garbage runs, which produce
both real NUL characters and the six-character JSON escape for NUL inside text
bound for jsonb. Either one makes the server reject the whole COPY with
UntranslatableCharacter, failing the entire resolution run -- a 5h50m
organization pass died that way with all of its judge work already paid for.

Every literal here is built from parts on purpose: a raw NUL in the source
makes the file itself unparseable, which is its own small demonstration of the
problem.
"""

from __future__ import annotations

import json

import pytest

from backend.core.io.postgres_copy import (
    _copy_escape,
    scrub_unstorable,
    strip_unstorable,
)

pytestmark = pytest.mark.unit

NUL = chr(0)
ESCAPE = "\\" + "u0000"


def test_real_nul_character_is_dropped() -> None:
    assert strip_unstorable("Direcci" + NUL + "on") == "Direccion"


def test_json_nul_escape_is_dropped() -> None:
    """jsonb rejects the NUL escape even though it is valid JSON."""

    payload = '{"name": "AC' + ESCAPE + 'ME"}'
    assert strip_unstorable(payload) == '{"name": "ACME"}'


@pytest.mark.parametrize("variant", [ESCAPE, "\\" + "U0000", "\\\\" + "u0000"])
def test_escape_variants_are_dropped(variant: str) -> None:
    assert "u0000" not in strip_unstorable("x" + variant + "y").lower()


def test_sanitising_runs_before_backslash_doubling() -> None:
    """Order matters.

    Escaping first doubles the backslash, and COPY then unescapes it back into
    the sequence the server refuses -- so a sanitiser applied afterwards would
    look correct in a unit test and still fail in Postgres.
    """

    assert "u0000" not in _copy_escape('{"n": "a' + ESCAPE + 'b"}').lower()


def test_ordinary_text_is_untouched() -> None:
    payload = json.dumps({"name": "Comité", "code": "C/FE"}, ensure_ascii=False)
    assert strip_unstorable(payload) == payload


def test_control_characters_still_escape_normally() -> None:
    assert _copy_escape("a\tb\nc") == "a\\tb\\nc"


def test_scrub_walks_nested_payloads() -> None:
    """The ORM binds jsonb directly and never passes through COPY escaping.

    A rationale or snapshot nested inside evidence carried the same bad byte
    through a different door and failed the same run.
    """

    payload = {
        "rationale": "same" + NUL + " org",
        "names": ["AC" + ESCAPE + "ME", "clean"],
        "nested": {"note": "x" + NUL},
        "count": 3,
    }
    scrubbed = scrub_unstorable(payload)
    assert scrubbed == {
        "rationale": "same org",
        "names": ["ACME", "clean"],
        "nested": {"note": "x"},
        "count": 3,
    }


def test_scrub_leaves_non_text_alone() -> None:
    assert scrub_unstorable({"n": 1, "ok": True, "none": None}) == {
        "n": 1,
        "ok": True,
        "none": None,
    }
