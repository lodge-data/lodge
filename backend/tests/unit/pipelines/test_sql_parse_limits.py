"""Token-limit handling for transform SQL validation.

sqlparse's default 10000-token grouping guard used to turn a long but valid
transform into an HTTP 500. Long queries now validate up to an explicit cap,
and anything above it is a clear TransformExecutionError (a 400 at the API).
"""

from __future__ import annotations

import uuid

import pytest
import sqlparse
from sqlparse.engine import grouping

from backend.core.agent.sql_exec.validation import SqlExecValidationMixin
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.sql import parse_limits
from backend.core.transforms.sql.validation import (
    _validate_project_scoped,
    _validate_select_only,
)

pytestmark = pytest.mark.unit

_PROJECT_ID = uuid.UUID("abcd1234-0000-0000-0000-000000000000")
_TABLE = "data_abcd1234_orders"


def _long_query(ctes: int) -> str:
    cte_sql = ",\n".join(
        f"c{i} AS (SELECT a, b, SUM(x) AS s FROM {_TABLE} WHERE a > {i} GROUP BY a, b)"
        for i in range(ctes)
    )
    union_sql = "\nUNION ALL\n".join(f"SELECT a, b, s FROM c{i}" for i in range(ctes))
    return f"WITH {cte_sql}\n{union_sql}"


def _token_count(sql: str) -> int:
    return sum(1 for _ in sqlparse.lexer.tokenize(sql))


def test_the_sqlparse_guard_is_raised_to_the_documented_cap() -> None:
    assert grouping.MAX_GROUPING_TOKENS >= parse_limits.MAX_SQL_TOKENS


def test_a_query_over_sqlparse_default_limit_validates() -> None:
    sql = _long_query(300)  # about 35KB, about 17k tokens
    assert 10_000 < _token_count(sql) <= parse_limits.MAX_SQL_TOKENS
    cleaned = _validate_select_only(sql)
    _validate_project_scoped(cleaned, _PROJECT_ID)


def test_a_query_over_the_cap_gets_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    sql = _long_query(40)
    count = _token_count(sql)
    monkeypatch.setattr(parse_limits, "MAX_SQL_TOKENS", 500)
    with pytest.raises(TransformExecutionError) as exc:
        _validate_select_only(sql)
    message = str(exc.value)
    assert "too large to validate" in message
    assert f"{count} tokens" in message
    assert "the limit is 500" in message
    assert "Split it into smaller transforms" in message


def test_excessive_nesting_gets_a_clear_error() -> None:
    sql = "SELECT " + "(" * 150 + "1" + ")" * 150
    with pytest.raises(TransformExecutionError, match="too deeply nested or complex"):
        _validate_select_only(sql)


def test_the_agent_sql_validator_returns_an_error_instead_of_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Validator(SqlExecValidationMixin):
        _READ_TYPES = frozenset({"SELECT"})

        def __init__(self) -> None:
            self._tables_meta = [{"pg_table_name": _TABLE}]

    monkeypatch.setattr(parse_limits, "MAX_SQL_TOKENS", 500)
    result = _Validator()._validate(_long_query(40))
    assert isinstance(result, dict)
    assert "too large to validate" in result["error"]


@pytest.mark.parametrize("name", ["raw", "data", "source", "value", "tab_rows"])
def test_a_cte_named_like_a_sql_keyword_is_still_a_select(name: str) -> None:
    sql = (
        f"WITH {name} AS (SELECT 1 AS a UNION ALL SELECT 2), "
        f"other AS (SELECT a FROM {name}) "
        f"SELECT a FROM {name} WHERE a > 1"
    )
    assert _validate_select_only(sql) == sql


@pytest.mark.parametrize(
    "sql",
    [
        "WITH raw AS (SELECT 1 AS a) DELETE FROM data_abcd1234_orders",
        "WITH raw AS (SELECT 1 AS a) INSERT INTO data_abcd1234_orders SELECT a FROM raw",
        "WITH raw AS (SELECT 1 AS a) UPDATE data_abcd1234_orders SET a = 1",
        "WITH raw AS (SELECT 1 AS a) DROP TABLE data_abcd1234_orders",
    ],
)
def test_a_keyword_named_cte_does_not_hide_a_non_select_statement(sql: str) -> None:
    with pytest.raises(TransformExecutionError):
        _validate_select_only(sql)


def test_dml_nested_in_a_keyword_named_cte_is_rejected() -> None:
    sql = "WITH raw AS (DELETE FROM data_abcd1234_orders RETURNING *) SELECT * FROM raw"
    with pytest.raises(TransformExecutionError, match="DML"):
        _validate_select_only(sql)


def test_a_keyword_named_cte_cannot_chain_a_second_statement() -> None:
    with pytest.raises(TransformExecutionError, match="exactly one statement"):
        _validate_select_only("WITH raw AS (SELECT 1) SELECT * FROM raw; DELETE FROM x")
