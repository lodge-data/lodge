"""Fold snapshot-pinned tabular row lineage into one edge plus snapshot pins.

Runs as the schema owner: the fold rewrites lineage for every tenant, and the
runtime role sees no lineage rows without an access principal. Each batch
commits on its own, so an interrupted run resumes from the edges still pinned.

    python -m backend.scripts.repairs.compact_tabular_lineage_snapshots            # report
    python -m backend.scripts.repairs.compact_tabular_lineage_snapshots --apply    # fold
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from dataclasses import asdict

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.core.db.urls import owner_database_url
from backend.modules.ontology.lineage_maintenance.asset_edges import (
    fold_tabular_lineage_snapshots,
)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(owner_database_url(), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        result = fold_tabular_lineage_snapshots(
            session,
            tenant_id=args.tenant_id,
            datatable_id=args.datatable_id,
            dry_run=not args.apply,
            entities_per_batch=args.entities_per_batch,
            max_batches=args.max_batches,
            on_batch=session.commit,
        )
        session.commit()
    print(json.dumps(asdict(result)))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument("--datatable-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--entities-per-batch", type=int, default=2_000)
    parser.add_argument("--max-batches", type=int, default=None)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
