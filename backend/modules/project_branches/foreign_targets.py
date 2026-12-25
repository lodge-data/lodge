"""Read and backfill the branch foreign-target registry.

``project_branch_foreign_targets`` lists, per branch and fact table, the
entities and relationships the branch wrote facts on without copying them
(see ``foreign_target_triggers``). Triggers keep it current for new writes;
:func:`backfill_foreign_targets` registers what a branch wrote before the
triggers existed.

The backfill probes from the Main side: it walks the project's targets in id
order through ``(project_id, tenant_id, id)`` indexes, keeps those not labelled
with the branch, and asks each fact table's target index whether a row with
the branch label points there. It never reads the branch's facts wholesale.
Every batch is idempotent, so a run resumes from the last reported cursor.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session

from backend.core.ontology.branch_visibility import BRANCH_COLUMN, branch_owned_sql
from backend.migrations.foreign_target_triggers import (
    REGISTRY_TABLE,
    TARGET_TABLES,
    ForeignTargetColumn,
)
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.foreign_target_triggers import (
    derived_foreign_target_columns,
)

KINDS: tuple[str, ...] = ("entity", "relationship")


@dataclass(frozen=True, order=True)
class ForeignTarget:
    kind: str
    target_id: uuid.UUID


@dataclass(frozen=True)
class BackfillCursor:
    kind: str
    after: uuid.UUID | None = None


@dataclass(frozen=True)
class BackfillBatch:
    scanned: int
    registered: int
    next_cursor: BackfillCursor | None


def foreign_targets(
    session: Session,
    branch_id: uuid.UUID,
    *,
    live_only: bool = False,
) -> dict[str, list[ForeignTarget]]:
    """Registered targets of ``branch_id``, grouped by fact table.

    ``live_only`` keeps only targets that still have a branch fact in that
    table, probing each fact table's target index once per registered target.
    """

    grouped: dict[str, list[ForeignTarget]] = {}
    rows = session.execute(
        text(
            f"SELECT table_name, target_kind, target_id FROM {REGISTRY_TABLE} "
            "WHERE branch_id = :branch_id ORDER BY table_name, target_kind, target_id"
        ),
        {"branch_id": branch_id},
    ).all()
    for table_name, kind, target_id in rows:
        grouped.setdefault(table_name, []).append(ForeignTarget(kind, target_id))
    if not live_only:
        return grouped
    by_table: dict[str, list[ForeignTargetColumn]] = {}
    for column in derived_foreign_target_columns():
        by_table.setdefault(column.table, []).append(column)
    live: dict[str, list[ForeignTarget]] = {}
    for table_name, targets in grouped.items():
        kept = [
            target
            for kind in KINDS
            for target in _live(
                session,
                branch_id,
                [c for c in by_table.get(table_name, []) if c.kind == kind],
                [t for t in targets if t.kind == kind],
            )
        ]
        if kept:
            live[table_name] = sorted(kept)
    return live


def _live(
    session: Session,
    branch_id: uuid.UUID,
    columns: list[ForeignTargetColumn],
    targets: list[ForeignTarget],
) -> list[ForeignTarget]:
    if not columns or not targets:
        return []
    kind = columns[0].kind
    found = session.scalars(
        text(
            "SELECT candidate.id FROM unnest(:ids) AS candidate(id) WHERE "
            + " OR ".join(_has_branch_fact(column, "candidate.id") for column in columns)
        ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))),
        {"ids": [target.target_id for target in targets], "branch_id": branch_id},
    ).all()
    return [ForeignTarget(kind, target_id) for target_id in found]


def _has_branch_fact(column: ForeignTargetColumn, target: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM {column.table} fact "
        f"WHERE fact.{column.column} = {target} "
        f"AND {branch_owned_sql('fact', param='branch_id', table=column.table)})"
    )


def backfill_batch(
    session: Session,
    branch: ProjectBranch,
    cursor: BackfillCursor,
    *,
    batch_size: int = 5000,
) -> BackfillBatch:
    """Register one batch of the project's ``cursor.kind`` targets.

    Returns the cursor for the next batch, or ``None`` when every kind is done.
    """

    target_table = TARGET_TABLES[cursor.kind]
    scope = "project_id = :project_id" + (
        " AND tenant_id = :tenant_id" if branch.tenant_id is not None else ""
    )
    after = "AND id > :after" if cursor.after is not None else ""
    rows = session.execute(
        text(
            f"SELECT id, {BRANCH_COLUMN} FROM {target_table} "
            f"WHERE {scope} {after} ORDER BY id LIMIT :limit"
        ),
        {
            "project_id": branch.project_id,
            "tenant_id": branch.tenant_id,
            "after": cursor.after,
            "limit": batch_size,
        },
    ).all()
    foreign_ids = [row_id for row_id, label in rows if label != branch.id]
    specs = [c for c in derived_foreign_target_columns() if c.kind == cursor.kind]
    registered = 0
    if foreign_ids and specs:
        # One statement per batch: every fact table probes the same candidates.
        hits = " UNION ALL ".join(
            f"SELECT '{spec.table}' AS table_name, candidate.id FROM candidate "
            f"WHERE {_has_branch_fact(spec, 'candidate.id')}"
            for spec in specs
        )
        result = session.execute(
            text(
                "WITH candidate AS MATERIALIZED (SELECT unnest(:ids) AS id) "
                f"INSERT INTO {REGISTRY_TABLE} "
                "(branch_id, table_name, target_kind, target_id, project_id) "
                "SELECT :branch_id, hit.table_name, :kind, hit.id, :project_id "
                f"FROM ({hits}) hit ON CONFLICT DO NOTHING"
            ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True)))),
            {
                "branch_id": branch.id,
                "kind": cursor.kind,
                "project_id": branch.project_id,
                "ids": foreign_ids,
            },
        )
        registered = int(getattr(result, "rowcount", 0) or 0)
    if len(rows) == batch_size:
        next_cursor: BackfillCursor | None = BackfillCursor(cursor.kind, rows[-1][0])
    else:
        remaining = KINDS[KINDS.index(cursor.kind) + 1 :]
        next_cursor = BackfillCursor(remaining[0]) if remaining else None
    return BackfillBatch(scanned=len(rows), registered=registered, next_cursor=next_cursor)


def backfill_foreign_targets(
    session: Session,
    branch_id: uuid.UUID,
    *,
    start: BackfillCursor | None = None,
    batch_size: int = 5000,
    after_batch: Callable[[BackfillBatch], None] | None = None,
) -> int:
    """Register every existing foreign target of ``branch_id``; returns rows added.

    ``after_batch`` runs after each batch (commit, progress, cancellation);
    passing its last ``next_cursor`` back as ``start`` resumes the run. The
    last batch marks the branch ``foreign_targets_registered_at``.
    """

    branch = session.get(ProjectBranch, branch_id)
    if branch is None:
        raise ValueError(f"project branch {branch_id} does not exist")
    cursor: BackfillCursor | None = start or BackfillCursor(KINDS[0])
    total = 0
    while cursor is not None:
        batch = backfill_batch(session, branch, cursor, batch_size=batch_size)
        total += batch.registered
        if batch.next_cursor is None:
            # Every kind is done: a layered merge may rely on the registry.
            branch.foreign_targets_registered_at = utcnow()
            session.add(branch)
        if after_batch is not None:
            after_batch(batch)
        cursor = batch.next_cursor
    return total


__all__ = [
    "BackfillBatch",
    "BackfillCursor",
    "ForeignTarget",
    "backfill_batch",
    "backfill_foreign_targets",
    "foreign_targets",
]
