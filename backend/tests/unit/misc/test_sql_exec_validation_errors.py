"""What a rejected statement tells the caller.

Every rejection here is read by an agent that has no other way to learn the
schema, so an error that names the problem without naming the alternatives
leaves it guessing. These assert the alternatives are always named.
"""

from __future__ import annotations

from backend.core.agent.sql_exec.validation import SqlExecValidationMixin


class _Validator(SqlExecValidationMixin):
    _READ_TYPES = frozenset({"SELECT"})

    def __init__(self, *names: str) -> None:
        self._tables_meta = [{"pg_table_name": name} for name in names]


def test_a_schema_qualified_reference_is_told_what_is_available() -> None:
    """Reaching for pg_catalog is how an agent asks "what tables exist?". This
    branch used to answer only "not allowed", so the question went unanswered
    and the next attempt was another guess."""
    result = _Validator("sales", "shipments")._validate(
        "SELECT tablename FROM pg_catalog.pg_tables"
    )

    assert isinstance(result, dict)
    assert "pg_catalog.pg_tables" in result["error"]
    assert "Available: sales, shipments" in result["error"]


def test_an_unknown_table_is_told_what_is_available() -> None:
    result = _Validator("sales")._validate("SELECT * FROM nope")

    assert isinstance(result, dict)
    assert "Available: sales" in result["error"]


def test_a_project_with_no_relations_says_none_rather_than_nothing() -> None:
    result = _Validator()._validate("SELECT tablename FROM pg_catalog.pg_tables")

    assert isinstance(result, dict)
    assert "Available: (none)" in result["error"]


def test_a_valid_statement_still_passes() -> None:
    result = _Validator("sales")._validate("SELECT * FROM sales")

    assert not isinstance(result, dict), result
