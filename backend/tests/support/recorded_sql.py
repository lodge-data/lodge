"""Render statements captured by fake sessions in unit tests.

Planner-statistics refreshes go through the owner function
``lodge_analyze_table(:table)``, so the table name is a bound parameter, not
part of the SQL text. Recorders render that call with its table inlined so a
test can still assert which table was analyzed and that it went through the
owner function.
"""

from __future__ import annotations

from collections.abc import Mapping

ANALYZE_CALL = "SELECT lodge_analyze_table(:table)"


def recorded_statement(statement: object, params: object | None = None) -> str:
    sql = str(statement)
    if sql == ANALYZE_CALL and isinstance(params, Mapping):
        return f"SELECT lodge_analyze_table('{params['table']}')"
    return sql


def analyze_call(table: str) -> str:
    """What ``recorded_statement`` renders for an analyze of ``table``."""
    return f"SELECT lodge_analyze_table('{table}')"
