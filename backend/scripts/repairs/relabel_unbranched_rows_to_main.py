"""Return branch-labelled rows of the unbranched plane to Main.

``UNBRANCHED_PLANE_TABLES`` hold tenant and person facts no branch owns. Rows
written before a table joined the plane still carry the label of the branch
that was checked out, which hides them from Main's readers (usage from billing
and allowances) and exposes them to that branch's purge. This relabels them
to Main in bounded, committed batches, then validates the table's constraints
left NOT VALID by its migration (``ck_<table>_unbranched`` and the SET NULL
branch key), so the database refuses a label from then on. Validating is DDL,
so the script connects as the schema owner (``LODGE_DATABASE_MIGRATION_URL``).

Dry run by default: it prints what would change, grouped by tenant and by the
state of the labelling branch, and writes nothing. Relabelling usage makes it
count against the tenant's allowances, which are hard caps: check the
``quantity`` column of the dry run against ``resource_status`` first.

Usage:
    uv run python -m backend.scripts.repairs.relabel_unbranched_rows_to_main
    uv run python -m backend.scripts.repairs.relabel_unbranched_rows_to_main --apply
"""

from __future__ import annotations

import argparse
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine

from backend.core.db.urls import owner_database_url
from backend.core.project_branches.contract import UNBRANCHED_PLANE_TABLES

#: Extra columns summarised per table: what the rows mean to their readers.
_DETAIL: dict[str, tuple[str, str]] = {
    "usage_events": ("metric", "sum(t.quantity)"),
}


def _checked(table: str) -> str:
    # Table names come from the manifest, never from input; refuse anything else.
    if table not in UNBRANCHED_PLANE_TABLES:
        raise ValueError(f"{table} is not in UNBRANCHED_PLANE_TABLES")
    return table


def summarize(session: Session, table: str) -> list[dict[str, Any]]:
    """Labelled rows by tenant, branch state and the table's detail column."""

    table = _checked(table)
    group, measure = _DETAIL.get(table, ("NULL", "NULL"))
    rows = session.execute(
        text(
            f"SELECT t.tenant_id, coalesce(b.status, 'deleted') AS branch_status, "
            f"{group} AS detail, count(*) AS rows, {measure} AS quantity, "
            f"count(DISTINCT t.project_branch_id) AS branches "
            f"FROM {table} t LEFT JOIN project_branches b ON b.id = t.project_branch_id "
            f"WHERE t.project_branch_id IS NOT NULL "
            f"GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
        )
    ).mappings()
    return [dict(row) for row in rows]


def relabel(session: Session, table: str, *, batch_size: int = 5_000) -> int:
    """Relabel every labelled row to Main, one committed batch at a time."""

    table = _checked(table)
    started = time.monotonic()
    total = 0
    while True:
        result = session.execute(
            text(
                f"UPDATE {table} SET project_branch_id = NULL WHERE id IN ("
                f"SELECT id FROM {table} WHERE project_branch_id IS NOT NULL LIMIT :limit)"
            ),
            {"limit": batch_size},
        )
        moved = int(getattr(result, "rowcount", 0) or 0)
        session.commit()
        total += moved
        elapsed = time.monotonic() - started
        print(f"  {table}: relabelled {total} elapsed={elapsed:.0f}s", flush=True)
        if moved < batch_size:
            return total


def validate(session: Session, table: str) -> list[str]:
    """Validate the table's NOT VALID constraints; returns their names.

    VALIDATE takes a lock that lets reads and writes continue while it scans.
    """

    table = _checked(table)
    names = list(
        session.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass(:table) AND NOT convalidated ORDER BY conname"
            ),
            {"table": table},
        ).scalars()
    )
    for name in names:
        session.execute(text(f'ALTER TABLE {table} VALIDATE CONSTRAINT "{name}"'))
        session.commit()
    return names


def main() -> None:
    from backend.models.registry import register_models

    register_models()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write; default is a dry run")
    parser.add_argument("--table", choices=sorted(UNBRANCHED_PLANE_TABLES), action="append")
    parser.add_argument("--batch-size", type=int, default=5_000)
    args = parser.parse_args()

    engine = create_engine(owner_database_url(), pool_pre_ping=True, poolclass=NullPool)
    with Session(engine) as session:
        for table in args.table or sorted(UNBRANCHED_PLANE_TABLES):
            summary = summarize(session, table)
            print(f"{table}: {sum(row['rows'] for row in summary)} labelled rows")
            for row in summary:
                print(
                    f"  tenant={row['tenant_id']} branch={row['branch_status']} "
                    f"detail={row['detail']} rows={row['rows']} "
                    f"quantity={row['quantity']} branches={row['branches']}"
                )
            if not args.apply:
                continue
            session.rollback()
            moved = relabel(session, table, batch_size=args.batch_size)
            validated = validate(session, table)
            print(f"{table}: relabelled {moved}; validated {validated}")
    if not args.apply:
        print("dry run: nothing written (pass --apply to relabel)")


if __name__ == "__main__":
    main()
