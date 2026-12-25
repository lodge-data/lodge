"""Move exact ledger batches with the merge operator's current input authority."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from itertools import groupby

from sqlalchemy import text
from sqlmodel import Session

from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.project_branches.merge_input_writes import lock_merge_inputs, merge_input_write
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    UNSETTLED_SQL,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_progress import rowcount


def move_ledger_in_key_order(
    session: Session,
    *,
    source: uuid.UUID,
    target: uuid.UUID,
    moved: Callable[[int], None],
    unsettled_only: bool = False,
    run: ProjectBranchMergeRun | None = None,
) -> int:
    """Move the ledger through its resource index, checkpointing each locked batch."""

    unsettled = f"AND {UNSETTLED_SQL} " if unsettled_only else ""
    total = 0
    after: tuple[str, uuid.UUID] | None = None
    update = text(
        "UPDATE project_branch_changes SET branch_id = :target "
        "WHERE branch_id = :source AND id = ANY(:ids)"
    ).bindparams(uuid_array("ids"))
    while True:
        lock_merge_inputs(session, run)
        cursor = "AND (resource_kind, resource_id) > (:after_kind, :after_id) " if after else ""
        batch = session.execute(
            text(
                "SELECT id, resource_kind, resource_id FROM project_branch_changes "
                "WHERE branch_id = :source "
                f"{unsettled}{cursor}ORDER BY resource_kind, resource_id LIMIT :limit FOR UPDATE"
            ),
            {
                "source": source,
                "limit": BATCH_SIZE,
                "after_kind": after[0] if after else None,
                "after_id": after[1] if after else None,
            },
        ).all()
        if not batch:
            return total
        updated = 0
        for kind, group in groupby(batch, key=lambda row: str(row.resource_kind)):
            rows = list(group)
            with merge_input_write(session, run, kind, (row.resource_id for row in rows)):
                updated += rowcount(
                    session.execute(
                        update,
                        {"source": source, "target": target, "ids": [row.id for row in rows]},
                    )
                )
        if updated != len(batch):
            raise ValueError("branch ledger changed while its merge was running")
        after = (str(batch[-1].resource_kind), batch[-1].resource_id)
        total += updated
        moved(updated)
