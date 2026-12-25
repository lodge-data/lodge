"""What a layered merge must know before it plans.

Three things a merge needs because it makes every branch-labelled row Main at
once (docs/architecture/project-branch-layered-main.md):

- the foreign-target registry must be complete for the branch
  (:func:`ensure_foreign_targets_registered` runs the backfill for a branch that
  wrote before the registry triggers, in committed and resumable batches);
- every branch row of a layered resource table must have a ledger row
  (:func:`ledger_parity_check`): a row written without one would become Main
  without review;
- the readiness verdict holds for Main as of a watermark
  (:func:`readiness_watermark`), so the flip re-checks only Main rows written
  after it (``merge_layered_recheck``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.migrations.foreign_target_triggers import TARGET_TABLES
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.project_branches.foreign_targets import BackfillCursor, backfill_batch
from backend.modules.project_branches.merge_layered_plan import UNSETTLED_SQL

#: Layered tables whose rows are resources in the change ledger, by kind.
RESOURCE_TABLES: dict[str, str] = {
    kind: table
    for kind, table in TARGET_TABLES.items()
    if "id" in LAYERED_TABLES[table].promotion_targets
}
_NAME_COLUMNS = {"entities": "canonical_name", "entity_relationships": "relationship_type"}
BACKFILL_KEY = "registry_backfill"
BACKFILL_BATCH_SIZE = 5_000


def readiness_watermark(session: Session) -> int:
    """The oldest transaction id this transaction's readiness reads might miss.

    Every transaction below it had finished before readiness started, so a
    Main row version it wrote is the version readiness read.
    """

    return int(
        session.execute(
            text("SELECT pg_snapshot_xmin(pg_current_snapshot())::text::bigint")
        ).scalar_one()
    )


def ensure_foreign_targets_registered(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit_batch: Callable[[], None],
    checkpoint: Callable[[], None] | None,
    publish: Callable[[int], None],
) -> int:
    """Backfill the registry for a branch that wrote before its triggers existed.

    Each batch commits with its cursor in the run report, so a resumed run
    continues where the last one stopped; the branch is marked registered
    when every kind is done. Returns the targets registered by this call.
    """

    if branch.foreign_targets_registered_at is not None:
        return 0
    saved = (run.report or {}).get(BACKFILL_KEY) or {}
    cursor: BackfillCursor | None = BackfillCursor(
        saved.get("kind", "entity"),
        uuid.UUID(saved["after"]) if saved.get("after") else None,
    )
    registered = 0
    while cursor is not None:
        if checkpoint is not None:
            checkpoint()
        batch = backfill_batch(session, branch, cursor, batch_size=BACKFILL_BATCH_SIZE)
        registered += batch.registered
        cursor = batch.next_cursor
        progress: dict[str, Any] = {
            "kind": cursor.kind if cursor else None,
            "after": str(cursor.after) if cursor and cursor.after else None,
            "registered": int(saved.get("registered", 0)) + registered,
        }
        if cursor is None:
            branch.foreign_targets_registered_at = utcnow()
            session.add(branch)
            progress["done"] = True
        run.report = {**(run.report or {}), BACKFILL_KEY: progress}
        session.add(run)
        commit_batch()
        publish(batch.scanned)
    return registered


def ledger_parity_check(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    """Every branch row of a layered resource table has a live ledger row.

    Counts come from indexes: the table's ``project_branch_id`` index and the
    ledger's live-row index. A live ledger row whose branch row is gone is
    harmless (nothing becomes Main); committed ones fail
    ``committed_resources_present`` and unsettled ones are counted here, through
    the unsettled-change index, so they do not hide an unledgered row.
    """

    failures: list[str] = []
    total = 0
    for kind, table in RESOURCE_TABLES.items():
        params = {"branch": branch.id, "kind": kind}
        rows, live, missing = session.execute(
            text(
                f"SELECT (SELECT count(*) FROM {table} WHERE project_branch_id = :branch), "
                "(SELECT count(*) FROM project_branch_changes WHERE branch_id = :branch "
                "AND resource_kind = :kind AND change_type <> 'deleted'), "
                "(SELECT count(*) FROM project_branch_changes change WHERE "
                f"change.branch_id = :branch AND change.resource_kind = :kind AND {UNSETTLED_SQL} "
                "AND change.change_type <> 'deleted' AND NOT EXISTS (SELECT 1 FROM "
                f"{table} row WHERE row.id = change.resource_id "
                "AND row.project_branch_id = :branch))"
            ),
            params,
        ).one()
        excess = int(rows) - (int(live) - int(missing))
        if excess == 0:
            continue
        total += abs(excess)
        failures += [
            f"{kind}: {name} ({row_id})"
            for row_id, name in session.execute(
                text(
                    f"SELECT row.id, row.{_NAME_COLUMNS[table]} FROM {table} row "
                    "WHERE row.project_branch_id = :branch AND NOT EXISTS (SELECT 1 FROM "
                    "project_branch_changes change WHERE change.branch_id = :branch "
                    "AND change.resource_kind = :kind AND change.resource_id = row.id "
                    "AND change.change_type <> 'deleted') ORDER BY row.id LIMIT 5"
                ),
                params,
            )
        ]
    return {
        "name": "ledger_parity",
        "status": "passed" if not total else "failed",
        "detail": (
            "Every branch entity and relationship has a recorded change"
            if not total
            else f"{total} branch row(s) have no recorded change and would reach Main unreviewed"
        ),
        **({"examples": failures[:5], "count": total} if total else {}),
    }


__all__ = [
    "BACKFILL_KEY",
    "RESOURCE_TABLES",
    "ensure_foreign_targets_registered",
    "ledger_parity_check",
    "readiness_watermark",
]
