"""Reusable COPY staging for bounded PostgreSQL set-based writes."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Connection, ExceptionContext
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_mapping_rows

_STATE_PREFIX = "lodge_reusable_copy_stage:"

_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _identifier(value: str) -> str:
    if not _SQL_IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"invalid SQL identifier: {value!r}")
    return value


def _state_key(stage_table: str) -> str:
    return f"{_STATE_PREFIX}{stage_table}"


def _mark_ready(connection: Connection) -> None:
    for key, state in list(connection.info.items()):
        if isinstance(key, str) and key.startswith(_STATE_PREFIX) and state == "pending":
            connection.info[key] = "ready"


def _forget_rolled_back(connection: Connection) -> None:
    # Driver interrupts invalidate the physical connection before rollback.
    # Accessing info would reconnect and mask the original driver error.
    if connection.invalidated or connection.closed:
        return
    for key, state in list(connection.info.items()):
        if (
            isinstance(key, str)
            and key.startswith(_STATE_PREFIX)
            and state in {"pending", "uncertain"}
        ):
            connection.info.pop(key, None)


def _mark_savepoint_uncertain(connection: Connection, _name: str, _context: Any) -> None:
    if connection.invalidated or connection.closed:
        return
    # A pending creation may precede the savepoint or belong to it. Recheck
    # only after rollback; committed tables remain ready without another query.
    for key, state in list(connection.info.items()):
        if isinstance(key, str) and key.startswith(_STATE_PREFIX) and state == "pending":
            connection.info[key] = "uncertain"


def _forget_failed_stage_transaction(context: ExceptionContext) -> None:
    connection = context.connection
    if connection is None or connection.invalidated or connection.closed:
        return
    # The commit event precedes DBAPI commit. A failed commit may therefore
    # have marked a rolled-back creation ready; recheck all stages on errors.
    for key in list(connection.info):
        if isinstance(key, str) and key.startswith(_STATE_PREFIX):
            connection.info.pop(key, None)


def _ensure_stage_hooks(connection: Connection) -> None:
    if not event.contains(connection.engine, "handle_error", _forget_failed_stage_transaction):
        event.listen(connection.engine, "handle_error", _forget_failed_stage_transaction)
    for event_name, callback in (
        ("commit", _mark_ready),
        ("rollback", _forget_rolled_back),
        ("rollback_savepoint", _mark_savepoint_uncertain),
    ):
        if not event.contains(connection, event_name, callback):
            event.listen(connection, event_name, callback)


def ensure_reusable_copy_stage(
    session: Session,
    *,
    stage_table: str,
    like_table: str,
) -> None:
    """Create an unindexed temp table once per physical PostgreSQL connection."""

    stage_table = _identifier(stage_table)
    like_table = _identifier(like_table)
    connection = session.connection()
    key = _state_key(stage_table)
    _ensure_stage_hooks(connection)
    if connection.info.get(key) in {"pending", "ready"}:
        return

    session.execute(
        text(
            f"CREATE TEMPORARY TABLE IF NOT EXISTS {stage_table} "
            f"(LIKE {like_table} INCLUDING DEFAULTS) ON COMMIT PRESERVE ROWS"
        )
    )
    connection.info[key] = "pending"


def replace_reusable_copy_stage(
    session: Session,
    *,
    stage_table: str,
    like_table: str,
    column_names: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
    json_columns: Iterable[str] = (),
    analyze: bool = False,
) -> int:
    """Replace a reusable temp table's rows through PostgreSQL COPY."""

    stage_table = _identifier(stage_table)
    ensure_reusable_copy_stage(session, stage_table=stage_table, like_table=like_table)
    session.execute(text(f"TRUNCATE {stage_table}"))
    count = copy_insert_mapping_rows(
        session,
        table_name=stage_table,
        column_names=column_names,
        rows=rows,
        json_columns=json_columns,
    )
    if analyze and count:
        session.execute(text(f"ANALYZE {stage_table}"))
    return count


def clear_reusable_copy_stage(session: Session, stage_table: str) -> None:
    """Release staged payload pages immediately after the set-based merge."""

    session.execute(text(f"TRUNCATE {_identifier(stage_table)}"))


__all__ = [
    "clear_reusable_copy_stage",
    "ensure_reusable_copy_stage",
    "replace_reusable_copy_stage",
]
