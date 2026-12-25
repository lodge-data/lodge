"""Register the foreign targets a branch wrote before the registry triggers existed.

Walks the project's entities, then its relationships, in id order and records
each one the branch has a fact on without having copied it. Each batch commits,
and the printed cursor resumes an interrupted run.

Usage:
    uv run python -m backend.scripts.backfills.backfill_branch_foreign_targets --branch-id <uuid>
    uv run python -m backend.scripts.backfills.backfill_branch_foreign_targets \
        --branch-id <uuid> --kind relationship --after <uuid>
"""

from __future__ import annotations

import argparse
import time
import uuid

from sqlmodel import Session

from backend.modules.project_branches.foreign_targets import (
    KINDS,
    BackfillBatch,
    BackfillCursor,
    backfill_foreign_targets,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch-id", required=True, type=uuid.UUID)
    parser.add_argument("--kind", choices=KINDS, default=KINDS[0])
    parser.add_argument("--after", type=uuid.UUID, default=None)
    parser.add_argument("--batch-size", type=int, default=5000)
    args = parser.parse_args()

    engine = create_ontology_cli_engine()
    started = time.monotonic()
    scanned = 0
    with Session(engine) as session:

        def after_batch(batch: BackfillBatch) -> None:
            nonlocal scanned
            session.commit()
            scanned += batch.scanned
            cursor = batch.next_cursor
            resume = "done"
            if cursor is not None:
                resume = f"--kind {cursor.kind}"
                if cursor.after is not None:
                    resume += f" --after {cursor.after}"
            print(
                f"scanned={scanned} registered+={batch.registered} "
                f"elapsed={time.monotonic() - started:.0f}s resume: {resume}",
                flush=True,
            )

        total = backfill_foreign_targets(
            session,
            args.branch_id,
            start=BackfillCursor(args.kind, args.after),
            batch_size=args.batch_size,
            after_batch=after_batch,
        )
    print(f"registered {total} foreign targets in {time.monotonic() - started:.0f}s")


if __name__ == "__main__":
    main()
