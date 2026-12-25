"""Run Main compaction inside a test transaction, observing every batch boundary."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, SQLModel

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.project_branches.merge_classes import LAYERED_TABLES, MAIN_NAMESPACE_ID
from backend.modules.project_branches.compaction import (
    CompactionHooks,
    CompactionProgress,
    CompactionSettings,
)
from backend.modules.project_branches.compaction_member import compact_member
from backend.modules.project_branches.compaction_pacing import CompactionPacer


def reset_batch_settings(session: Session) -> None:
    """Undo ``begin_batch``: in a test the whole run is one outer transaction."""

    session.execute(
        text(
            "SELECT set_config('lodge.main_compaction', 'off', true), "
            "set_config('lock_timeout', '0', true), set_config('statement_timeout', '0', true)"
        )
    )


def compact(
    session: Session,
    branch_id: uuid.UUID,
    *,
    batch_rows: int = 5_000,
    on_batch: Callable[[str, CompactionProgress], None] | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[str, CompactionProgress]:
    """Compact a member with no throttle, calling ``on_batch`` after every commit."""

    hooks = CompactionHooks(
        checkpoint=checkpoint or (lambda: None),
        publish=on_batch or (lambda _stage, _progress: None),
        commit_fence=lambda _session: None,
        pacer=CompactionPacer.unpaced(batch_rows, sleep=lambda _seconds: None),
        sleep=lambda _seconds: None,
    )
    settings = CompactionSettings(io_per_index_entry=0.4, lock_retries=2)
    try:
        return compact_member(session, branch_id, settings, hooks)
    finally:
        reset_batch_settings(session)


def _model(table: str) -> Any:
    for mapper in SQLModel._sa_registry.mappers:  # type: ignore[attr-defined]
        if mapper.local_table.name == table:
            return mapper.class_
    raise LookupError(table)


RowKey = tuple[str, tuple[tuple[str, Any], ...]]
_ALL = {"include_all_project_branches": True}


def _load(session: Session, table: str, key: tuple[tuple[str, Any], ...]) -> Any:
    identity = dict(key)
    if len(identity) == 1:
        return session.get(_model(table), next(iter(identity.values())), execution_options=_ALL)
    return session.get(_model(table), identity, execution_options=_ALL)


def labelled_fingerprints(session: Session, branch_id: uuid.UUID) -> dict[RowKey, str]:
    """The fingerprint of every row of a layered table labelled with ``branch_id``."""

    fingerprints: dict[RowKey, str] = {}
    for table in sorted(LAYERED_TABLES):
        columns = [column.name for column in _model(table).__table__.primary_key.columns]
        for row in session.execute(
            text(f"SELECT {', '.join(columns)} FROM {table} WHERE project_branch_id = :branch"),
            {"branch": branch_id},
        ).all():
            key = tuple(zip(columns, row))
            fingerprints[(table, key)] = scoped_object_fingerprint(_load(session, table, key))
    return fingerprints


def fingerprints_of(session: Session, keys: list[RowKey]) -> dict[RowKey, str]:
    """Fingerprints of the same rows after compaction, whose namespace key is now Main's."""

    session.expire_all()
    result = {}
    for table, key in keys:
        namespace = LAYERED_TABLES[table].namespace_column
        compacted = tuple(
            (column, MAIN_NAMESPACE_ID if column == namespace else value) for column, value in key
        )
        result[(table, key)] = scoped_object_fingerprint(_load(session, table, compacted))
    return result


__all__ = [
    "compact",
    "fingerprints_of",
    "labelled_fingerprints",
    "reset_batch_settings",
]
