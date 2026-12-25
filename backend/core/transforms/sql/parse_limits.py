"""Bounded sqlparse entry points shared by every SQL validator.

sqlparse 0.5+ ships a DoS guard: grouping raises ``SQLParseError`` when
one token list holds more than ``MAX_GROUPING_TOKENS`` (default 10000)
tokens. That default rejects real customer transforms (a 42KB query with
many CTEs and UNION ALLs lexes to roughly 20k tokens), and the error used
to surface as a bare HTTP 500.

The guard is a module-level global, so it cannot be overridden per call
without racing other threads. Instead this module raises it exactly once,
at import, to ``MAX_SQL_TOKENS`` (idempotent, never lowers it), and
rejects anything larger *before* parsing by counting lexer tokens. The
lexer is linear and not subject to the guard, and a single list can never
hold more tokens than the whole statement, so the grouping guard can no
longer fire on token count. Parse cost is linear in this range (about 2s
at the cap), so the DoS protection is kept, just at a bounded, explicit
size (about 200KB of SQL). The grouping depth guard (100) is left alone
and its error is converted to the same clear message.
"""

from __future__ import annotations

import sqlparse
from sqlparse.engine import grouping
from sqlparse.exceptions import SQLParseError
from sqlparse.lexer import tokenize
from sqlparse.sql import Statement

MAX_SQL_TOKENS = 100_000

if grouping.MAX_GROUPING_TOKENS is not None and grouping.MAX_GROUPING_TOKENS < MAX_SQL_TOKENS:
    grouping.MAX_GROUPING_TOKENS = MAX_SQL_TOKENS


class SqlTooComplexError(ValueError):
    """The SQL is too large or too deeply nested to validate safely."""


def _check_size(sql: str) -> None:
    count = sum(1 for _ in tokenize(sql))
    if count > MAX_SQL_TOKENS:
        raise SqlTooComplexError(
            f"SQL is too large to validate ({count} tokens; the limit is "
            f"{MAX_SQL_TOKENS}). Split it into smaller transforms or simplify "
            "repeated expressions."
        )


def _complexity_error(exc: SQLParseError) -> SqlTooComplexError:
    return SqlTooComplexError(
        f"SQL is too deeply nested or complex to validate ({exc}). Split it "
        "into smaller transforms or simplify nested expressions."
    )


def strip_comments(sql: str) -> str:
    """``sqlparse.format(strip_comments=True)`` with the size bound."""
    _check_size(sql)
    try:
        return sqlparse.format(sql, strip_comments=True)
    except SQLParseError as exc:
        raise _complexity_error(exc) from exc


def parse(sql: str) -> tuple[Statement, ...]:
    """``sqlparse.parse`` with the size bound."""
    _check_size(sql)
    try:
        return sqlparse.parse(sql)
    except SQLParseError as exc:
        raise _complexity_error(exc) from exc
