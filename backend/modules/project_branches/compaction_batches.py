"""One short transaction of Main compaction: relabel a member's rows to base.

Every statement here runs in a transaction that ``begin_batch`` opened: a
one-second lock wait ceiling, a bounded statement, and the transaction-local
marker ``lodge.main_compaction`` that tells the triggers a relabel is not a
content change (migration 0603):

- ``bump_resolution_claim_coverage_generation_update`` does not invalidate the
  project's claim coverage: the rows were Main before and are Main after.
- ``lodge_refresh_entity_search_terms_bulk_update`` returns at once: search
  terms carry no label.
- The foreign-target registry triggers fire only on a non-NULL new label, and
  the adoption triggers only on INSERT, so neither sees a relabel.

Rows are picked in heap order with ``FOR UPDATE SKIP LOCKED``: a Main writer
holding a member row is never waited on, and the row is found again by the
revisit pass. ``updated_at`` is not touched; nothing but the label changes.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.project_branches.merge_layered_plan import main_label_assignments

#: The transaction-local setting the relabel-aware triggers read.
COMPACTION_MARKER = "lodge.main_compaction"


@dataclass
class BatchResult:
    """What one relabel statement did."""

    rows: int = 0
    #: Rows the statement locked and relabelled, and the heap block of the last one.
    last_block: int | None = None


def begin_batch(session: Session, *, lock_timeout: timedelta, statement_timeout: timedelta) -> None:
    """Bound this transaction and mark it as compaction. Call after every commit."""

    session.execute(
        text(
            "SELECT set_config('lock_timeout', :lock, true), "
            "set_config('statement_timeout', :statement, true), "
            f"set_config('{COMPACTION_MARKER}', 'on', true)"
        ),
        {
            "lock": f"{int(lock_timeout.total_seconds() * 1000)}ms",
            "statement": f"{int(statement_timeout.total_seconds() * 1000)}ms",
        },
    )


def _relabel(
    session: Session, table: str, member: uuid.UUID, where: str, params: dict[str, Any]
) -> BatchResult:
    """Lock up to ``:limit`` member rows matching ``where`` in heap order and relabel them.

    ``ctid = ANY(ARRAY(...))`` plans as a TID scan; joining ``picked`` on
    ``ctid`` plans as a hash join over every member row of the table, per batch.
    """

    rows = session.execute(
        text(
            f"""
            WITH picked AS MATERIALIZED (
                SELECT ctid AS row_ctid FROM {table}
                WHERE {where} AND project_branch_id = :member
                ORDER BY ctid
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            ), relabelled AS (
                UPDATE {table} AS row SET {main_label_assignments(table)}
                WHERE row.ctid = ANY(ARRAY(SELECT row_ctid FROM picked))
                  AND row.project_branch_id = :member
                RETURNING 1 AS relabelled
            )
            SELECT relabelled.*,
                   (SELECT (max(row_ctid)::text::point)[0]::bigint FROM picked) AS block
            FROM relabelled
            """
        ),
        {**params, "member": member},
    ).all()
    result = BatchResult(rows=len(rows))
    if rows:
        result.last_block = rows[0].block
    return result


def relabel_heap_range(
    session: Session,
    table: str,
    member: uuid.UUID,
    *,
    first_block: int,
    end_block: int,
    limit: int,
) -> BatchResult:
    """Relabel up to ``limit`` member rows in heap blocks ``[first_block, end_block)``.

    A TID range scan reads only those blocks. Rows another transaction holds
    are skipped, not waited on.
    """

    return _relabel(
        session,
        table,
        member,
        "ctid >= CAST(:first_tid AS tid) AND ctid < CAST(:end_tid AS tid)",
        {"first_tid": f"({first_block},0)", "end_tid": f"({end_block},0)", "limit": limit},
    )


def relabel_by_label(session: Session, table: str, member: uuid.UUID, *, limit: int) -> BatchResult:
    """Relabel member rows found through the label, in heap order: the revisit pass.

    Finds what the heap pass skipped and what a Main update moved behind its
    cursor. A member takes no writes, so this set only shrinks.
    """

    return _relabel(session, table, member, "TRUE", {"limit": limit})


def heap_blocks(session: Session, table: str) -> int:
    """The table's current size in heap blocks."""

    return int(
        session.execute(
            text(
                "SELECT pg_relation_size(CAST(:table AS regclass)) "
                "/ current_setting('block_size')::bigint"
            ),
            {"table": table},
        ).scalar_one()
    )


def index_count(session: Session, table: str) -> int:
    return int(
        session.execute(
            text("SELECT count(*) FROM pg_index WHERE indrelid = CAST(:table AS regclass)"),
            {"table": table},
        ).scalar_one()
    )


def labelled_rows(session: Session, table: str, member: uuid.UUID) -> int:
    """How many rows still carry the member's label (an index count on most tables)."""

    return int(
        session.execute(
            text(f"SELECT count(*) FROM {table} WHERE project_branch_id = :member"),
            {"member": member},
        ).scalar_one()
    )


def estimated_labelled_rows(session: Session, table: str, member: uuid.UUID) -> int:
    """The planner's estimate of ``labelled_rows``, for progress only.

    An exact count of a large member's rows (property values, say) can
    run past the run's statement timeout before compaction relabelled anything.
    """

    plan = session.execute(
        text(f"EXPLAIN (FORMAT JSON) SELECT 1 FROM {table} WHERE project_branch_id = :member"),
        {"member": member},
    ).scalar_one()
    if isinstance(plan, str):
        plan = json.loads(plan)
    return int(plan[0]["Plan"]["Plan Rows"])


def has_labelled_rows(session: Session, table: str, member: uuid.UUID) -> bool:
    return bool(
        session.execute(
            text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE project_branch_id = :member)"),
            {"member": member},
        ).scalar_one()
    )


__all__ = [
    "BatchResult",
    "COMPACTION_MARKER",
    "begin_batch",
    "has_labelled_rows",
    "heap_blocks",
    "index_count",
    "estimated_labelled_rows",
    "labelled_rows",
    "relabel_by_label",
    "relabel_heap_range",
]
