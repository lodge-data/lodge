"""Which recorded changes a value's history reads on Main and on a branch.

The tables that record changes (provenance, dated values, merges, state moves,
runs, domain events) are scoped to their exact branch, so a branch read alone
sees only what the branch itself did. A branch descends from Main: a record it
has not forked is Main's record, with Main's history, and a record it forked
was Main's until the fork, under Main's id. This module states that inheritance
once: the selected branch's own rows, plus Main's rows, cut at the fork for a
record the branch forked. On Main it is Main's rows only.

Record access is row-level security on the caller's connection; it applies to
every statement here unchanged.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, false, or_
from sqlalchemy.sql import ColumnElement
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause
from backend.models.project_branch_changes import ProjectBranchChange


def unhooked(statement: Any) -> Any:
    """``statement`` with the ambient branch filter off: it states its scope with
    :func:`inherited` (or reads the branch ledger) instead."""

    return statement.execution_options(include_all_project_branches=True)


@dataclass(frozen=True)
class Lineage:
    """The ids a record's history is recorded under, and where Main's part ends.

    ``ids`` are the record's own ids and, for each working copy, the Main id it
    was forked from. ``cut`` maps each forked Main id to the fork's time: Main's
    later changes to that record are Main's, not the branch's.
    """

    ids: list[uuid.UUID]
    cut: dict[uuid.UUID, datetime]
    origins: dict[uuid.UUID, uuid.UUID]


def fork_origins(
    session: Session, kind: str, project_id: uuid.UUID, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID, datetime]]:
    """Working-copy id -> (the Main id it was forked from, when) on the selected branch."""

    branch = current_project_branch_id()
    wanted = list(dict.fromkeys(ids))
    if branch is None or not wanted:
        return {}
    Change = ProjectBranchChange
    rows = session.exec(
        unhooked(
            select(
                col(Change.resource_id), col(Change.logical_resource_id), col(Change.created_at)
            ).where(
                col(Change.branch_id) == branch,
                col(Change.project_id) == project_id,
                col(Change.resource_kind) == kind,
                col(Change.resource_id).in_(wanted),
                col(Change.resource_id) != col(Change.logical_resource_id),
            )
        )
    ).all()
    return {
        row[0]: (row[1], row[2] if row[2].tzinfo else row[2].replace(tzinfo=UTC)) for row in rows
    }


def lineage(session: Session, kind: str, project_id: uuid.UUID, ids: list[uuid.UUID]) -> Lineage:
    forks = fork_origins(session, kind, project_id, ids)
    origins = {copy: origin for copy, (origin, _when) in forks.items()}
    return Lineage(
        ids=list(dict.fromkeys([*ids, *origins.values()])),
        cut={origin: when for origin, when in forks.values()},
        origins=origins,
    )


def inherited(
    model: Any,
    *,
    record_column: Any | None = None,
    time_column: Any | None = None,
    record: Lineage | None = None,
) -> ColumnElement[bool]:
    """Rows of ``model`` the selected scope's history includes.

    With ``record``, Main's rows about a forked id count only up to the fork,
    by ``time_column``.
    """

    branch = current_project_branch_id()
    main = main_owned_clause(model)
    if branch is None:
        return main
    own = owned_by_clause(model, branch)
    if record is None or not record.cut or record_column is None or time_column is None:
        return or_(own, main)
    forked = list(record.cut)
    kept = [
        and_(col(record_column) == origin, col(time_column) <= when)
        for origin, when in record.cut.items()
    ]
    return or_(
        own,
        and_(main, ~col(record_column).in_(forked)),
        and_(main, or_(*kept) if kept else false()),
    )


__all__ = ["Lineage", "fork_origins", "inherited", "lineage", "unhooked"]
