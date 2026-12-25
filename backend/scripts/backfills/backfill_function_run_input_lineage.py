"""Backfill consumed_by lineage edges for historical function-backed operation runs.

Function-backed operation runs configured with a ``graph_snapshot`` adapter
input have always stored the exact graph they evaluated in
``ontology_operation_input_snapshots`` (see
``backend.modules.ontology.operations.input_snapshots``), but until the
matching live-path change landed, execution recorded no lineage edge from
those entities to the run that read them. Existing projects therefore have
snapshots on disk with no ``consumed_by`` edges pointing at them.

This script walks every stored snapshot in a project (any branch) and calls
the same ``_record_function_run_input_lineage`` helper (see
``backend.modules.ontology.operations.effects_lineage``) the live path now
calls, so backfilled edges are byte-for-byte the same shape a fresh run
would produce. Idempotent via
``record_asset_edges_bulk``'s dedup key: re-running this script, or running
it after the live path has already recorded a run's edges, is a no-op for
every row it has already covered.

Defaults to a dry run: the report says what would be recorded, then the
transaction is rolled back. Pass ``--apply`` to persist.

    python -m backend.scripts.backfills.backfill_function_run_input_lineage \\
        --project-id <uuid> --apply
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, create_engine, select

from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effects_lineage import (
    _record_function_run_input_lineage,
)
from backend.modules.ontology.operations.input_snapshots import (
    InputSnapshotIntegrityError,
    verify_input_snapshot_row,
)

#: Snapshots are paged rather than loaded all at once so a project with many
#: historical function-backed runs never holds more than one page of parsed
#: snapshot JSON in memory at a time.
_PAGE_SIZE = 500


def backfill_function_run_input_lineage(
    session: Session,
    *,
    project_id: uuid.UUID,
    apply: bool,
) -> dict[str, Any]:
    """Record consumed_by edges for every stored function-adapter snapshot in a project.

    Pages through ``ontology_operation_input_snapshots`` for the project
    across every branch, verifying each snapshot against its run's recorded
    digest before recording edges. Each row is processed inside the run's
    own branch scope (``selected_branch_scope(run.project_branch_id)``) so
    the recorded edges land on the same branch as the run, and a select
    triggered while recording (e.g. resolving the entity/run endpoints)
    never crosses into a sibling branch. The snapshot row is verified in
    place from the page it was already fetched on -- no second per-row
    query to re-load what the pagination query already returned.
    """
    counts = {
        "snapshots_seen": 0,
        "snapshots_verified": 0,
        "integrity_errors": 0,
        "edges_recorded": 0,
    }
    last_id: uuid.UUID | None = None
    while True:
        stmt = (
            select(OntologyOperationInputSnapshot, OntologyOperationRun)
            .join(
                OntologyOperationRun,
                col(OntologyOperationInputSnapshot.operation_run_id)
                == col(OntologyOperationRun.id),
            )
            .where(col(OntologyOperationInputSnapshot.project_id) == project_id)
            .order_by(col(OntologyOperationInputSnapshot.id))
            .limit(_PAGE_SIZE)
            .execution_options(include_all_project_branches=True)
        )
        if last_id is not None:
            stmt = stmt.where(col(OntologyOperationInputSnapshot.id) > last_id)
        page = session.execute(stmt).all()
        if not page:
            break
        for snapshot_row, run in page:
            last_id = snapshot_row.id
            counts["snapshots_seen"] += 1
            with selected_branch_scope(run.project_branch_id):
                try:
                    parsed = verify_input_snapshot_row(snapshot_row, run)
                except InputSnapshotIntegrityError:
                    counts["integrity_errors"] += 1
                    continue
                counts["snapshots_verified"] += 1
                counts["edges_recorded"] += _record_function_run_input_lineage(
                    session, run=run, snapshot=parsed
                )
        if len(page) < _PAGE_SIZE:
            break
    if apply:
        session.commit()
    else:
        session.rollback()
    return counts


def _report(session: Session, *, project_id: uuid.UUID, apply: bool) -> dict[str, Any]:
    project = session.get(Project, project_id)
    if project is None:
        return {"project": None, "error": "project not found"}
    result = backfill_function_run_input_lineage(session, project_id=project_id, apply=apply)
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "options": {"apply": apply},
        "backfill": result,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = _report(session, project_id=args.project_id, apply=args.apply)
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return 2 if payload.get("error") else 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _json_default(value: Any) -> str:
    if isinstance(value, uuid.UUID | datetime | date):
        return str(value)
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
