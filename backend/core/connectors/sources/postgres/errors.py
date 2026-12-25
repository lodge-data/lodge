"""Postgres connector errors and taxonomy mapping."""

from __future__ import annotations

from backend.core.connectors.sources.base import ConnectorError
from backend.core.connectors.sources.errors import (
    ConnectorErrorKind,
    classify_common_errors,
    truncate_error_message,
)


class PostgresConfigError(ValueError):
    """Raised when the operator-supplied config is missing required fields."""


class PostgresSchemaError(RuntimeError):
    """Raised when a table in the allowlist doesn't exist or lacks a cursor column."""


def categorize_postgres_error(exc: BaseException) -> ConnectorError:
    """Map psycopg2 errors to the unified taxonomy."""

    try:
        import psycopg2
        from psycopg2 import errors as pg_errors
    except ImportError:  # pragma: no cover - psycopg2 always present
        psycopg2 = None  # type: ignore[assignment,misc]
        pg_errors = None  # type: ignore[assignment,misc]

    common = classify_common_errors(exc)
    if common is not None:
        return common

    message = truncate_error_message(exc)

    if isinstance(exc, PostgresConfigError):
        return ConnectorError.from_kind(
            ConnectorErrorKind.CONFIG_INVALID,
            message=message,
        )
    if isinstance(exc, PostgresSchemaError):
        return ConnectorError.from_kind(
            ConnectorErrorKind.SCHEMA_MISMATCH,
            message=message,
        )
    if pg_errors is not None and isinstance(exc, pg_errors.InsufficientPrivilege):
        return ConnectorError.from_kind(
            ConnectorErrorKind.AUTH_REVOKED,
            message=message,
        )
    if pg_errors is not None and isinstance(
        exc,
        (
            pg_errors.UndefinedTable,
            pg_errors.UndefinedColumn,
            pg_errors.UndefinedObject,
        ),
    ):
        return ConnectorError.from_kind(
            ConnectorErrorKind.SCHEMA_MISMATCH,
            message=message,
        )
    if pg_errors is not None and isinstance(exc, pg_errors.QueryCanceled):
        return ConnectorError.from_kind(
            ConnectorErrorKind.UPSTREAM_5XX,
            message=message,
        )
    if psycopg2 is not None and isinstance(exc, psycopg2.OperationalError):
        pgcode = getattr(exc, "pgcode", None)
        if pgcode in ("28P01", "28000"):
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message=message,
            )
        if "password authentication failed" in message.lower():
            return ConnectorError.from_kind(
                ConnectorErrorKind.AUTH_REVOKED,
                message=message,
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.NETWORK,
            message=message,
        )

    return ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=message)
