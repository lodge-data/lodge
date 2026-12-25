"""``lodge_json_string`` must match Python's ``json.dumps`` and stay linear."""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.owner_privileges import schema_owner

MIGRATION_PATH = (
    Path(__file__).resolve().parents[3] / "migrations" / "versions" / "0574_linear_json_string.py"
)


def _migration() -> object:
    spec = importlib.util.spec_from_file_location("migration_0574", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pytestmark = pytest.mark.integration

CASES = [
    "",
    "plain ascii, punctuation !#$%&'()*+,-./:;<=>?@[]^_`{|}~",
    'quotes " and back\\slashes',
    "control\tchars\nnew\rline\x08\x0c\x01\x1f",
    # DEL passes through raw in both the old and the new function (Python
    # would escape it); the contract here is "output unchanged".
    "delete\x7fchar",
    "accents éàü and ß, Cyrillic Ёж, Hindi होर्मुज",
    "emoji 🌊🚢 and 𝔘𝔫𝔦𝔠𝔬𝔡𝔢",
    'mixed: "q" \\ é 🌊\n',
]


def test_lodge_json_string_matches_json_dumps_and_is_linear(db_session: Session) -> None:
    migration = _migration()
    with schema_owner(db_session):
        db_session.execute(text(str(migration.LODGE_JSON_STRING_SQL)))
        db_session.execute(
            text(
                str(migration.PREVIOUS_LODGE_JSON_STRING_SQL).replace(
                    "lodge_json_string(", "lodge_json_string_previous(", 1
                )
            )
        )
    for case in CASES:
        got = db_session.execute(text("SELECT lodge_json_string(:v)"), {"v": case}).scalar()
        before = db_session.execute(
            text("SELECT lodge_json_string_previous(:v)"), {"v": case}
        ).scalar()
        assert got == before, case
        if "\x7f" not in case:
            assert got == json.dumps(case), case
    # Under the per-character ``substr`` walk this took minutes on a
    # multibyte text; a 200 KB summary must now come back in seconds.
    long_text = ("Advisory: réseau compromis — see https://example.test/x?y=1 " * 4000)[:200_000]
    started = time.perf_counter()
    got = db_session.execute(text("SELECT lodge_json_string(:v)"), {"v": long_text}).scalar()
    elapsed = time.perf_counter() - started
    assert got == json.dumps(long_text)
    assert elapsed < 10, f"{elapsed:.1f}s for 200 KB"
