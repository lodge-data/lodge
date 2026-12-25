"""Repair DataTable row counts left too low by overlapping upsert deletes (dry run by default).

Why: before the upsert delete scan skipped rows already removed, re-upserting
the same keys wrote delete files naming those rows again. Reads stayed right,
but counts computed as data rows minus delete rows came out low, and a model
run pinned to such a transaction was refused at staging ("exported 782 rows;
the admitted snapshot has 488"). The writer is fixed; this repairs tables
written before the fix. See backend/core/tables/transactions/count_repair.py.

What ``--apply`` writes, per affected table:

1. If the head count is wrong, compaction of the table (in its own branch
   scope), which closes every overlapping delete file and recomputes the count.
2. ``data_table_transactions.effective_row_count`` set to the true count at
   that transaction, for every transaction whose recorded value differs, only
   while it still holds the planned value.

Each table prints one JSON line. Undo for step 2: restore ``recorded`` from the
printed lines. Compaction changes only file layout, never a logical row.

Usage:
    python -m backend.scripts.repairs.repair_upsert_redelete_counts [--datatable-id <uuid> ...] [--apply]
"""

from __future__ import annotations

import argparse
import json
import uuid

from sqlmodel import Session

from backend.core.db.session import set_control_session_factory
from backend.core.tables.transactions.count_repair import (
    apply_table,
    candidate_tables,
    plan_table,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--datatable-id", action="append", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true", help="write; default is a dry run")
    args = parser.parse_args()

    engine = create_ontology_cli_engine()
    # Blob reads resolve the table's tenant storage through a control session.
    set_control_session_factory(lambda: Session(engine))
    affected = 0
    with Session(engine) as session:
        candidates = candidate_tables(session)
        if args.datatable_id:
            wanted = set(args.datatable_id)
            candidates = [c for c in candidates if c[0] in wanted]
        for datatable_id, branch_id in candidates:
            repair = plan_table(session, datatable_id, branch_id)
            session.rollback()
            if repair is None:
                continue
            affected += 1
            line = repair.as_dict()
            if args.apply:
                line["written"] = apply_table(session, repair)
                session.commit()
            print(json.dumps(line), flush=True)
    print(
        json.dumps(
            {
                "mode": "apply" if args.apply else "dry_run",
                "candidates": len(candidates),
                "affected": affected,
            }
        )
    )


if __name__ == "__main__":
    main()
