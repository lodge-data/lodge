"""Object-storage restore-drill CLI.

Uses ``start`` and ``run`` subcommands, plus a single-shot ``run`` that
handles start + finalize in one invocation. Recommended cadence is
operator's choice; the drill is cheap enough to run nightly.

    # nightly host cron (default sample size of 10)
    docker compose exec -T api python -m \
      backend.scripts.ops.object_storage_restore_drill run --source scheduled

Exit codes:
    0 — drill passed (every sampled blob read back cleanly, or
        no blobs are tracked yet)
    1 — drill ran but at least one blob failed to read
    2 — drill could not run (engine failure, sampling error)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from typing import Optional

from sqlmodel import Session, create_engine

import backend.modules.object_storage.restore_drill as restore_drill
from backend.config import settings
from backend.models.operations.object_storage_restore_drills import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
)

logger = logging.getLogger("object_storage_restore_drill")


def _engine():
    return create_engine(settings.database_url, pool_pre_ping=True)


def _cmd_start(args: argparse.Namespace) -> int:
    with Session(_engine()) as session:
        row = restore_drill.record_drill_start(
            session,
            actor_user_id=None,
            source=args.source,
        )
    print(str(row.id))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    drill_id: Optional[uuid.UUID]
    with Session(_engine()) as session:
        if args.drill_id:
            try:
                drill_id = uuid.UUID(args.drill_id)
            except ValueError:
                logger.error("--drill-id is not a valid UUID")
                return 2
        else:
            row = restore_drill.record_drill_start(
                session,
                actor_user_id=None,
                source=args.source,
            )
            drill_id = row.id

        try:
            result = restore_drill.run_drill(session, sample_size=args.sample_size)
        except ValueError as exc:
            # Out-of-range sample_size — surface as the drill's
            # documented exit code 2 with a clean operator message
            # instead of a stack trace.
            logger.error("invalid sample-size: %s", exc)
            # Mark the drill row as failure so the dashboard sees
            # the attempted run rather than a stuck running row.
            restore_drill.record_drill_finish(
                session,
                drill_id,
                result=restore_drill.DrillResult(sample_size=0, error=str(exc)),
            )
            return 2
        restore_drill.record_drill_finish(session, drill_id, result=result)

    payload = {
        "drill_id": str(drill_id),
        "passed": result.passed,
        "sample_size": result.sample_size,
        "success_count": result.success_count,
        "failure_count": result.failure_count,
        "failed_keys": [{"key": fk.key, "reason": fk.reason} for fk in result.failed_keys],
        "error": result.error,
    }
    print(json.dumps(payload, indent=2, default=str))

    if result.error:
        return 2
    return 0 if result.passed else 1


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        prog="python -m backend.scripts.ops.object_storage_restore_drill",
        description="Lodge object-storage restore-drill recorder + runner.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="Insert a 'running' drill row and print the drill_id.")
    p_start.add_argument(
        "--source",
        choices=[SOURCE_MANUAL, SOURCE_SCHEDULED],
        default=SOURCE_SCHEDULED,
    )

    p_run = sub.add_parser(
        "run",
        help="Sample N blobs, probe each, and finalize the drill row.",
    )
    p_run.add_argument(
        "--sample-size",
        type=int,
        default=restore_drill.DEFAULT_SAMPLE_SIZE,
        help=(f"How many blobs to sample (default {restore_drill.DEFAULT_SAMPLE_SIZE}). 1..1000."),
    )
    p_run.add_argument(
        "--drill-id",
        help=(
            "Existing drill UUID (from `start`). If omitted, a new drill row "
            "is created so single-shot invocations still produce a record."
        ),
    )
    p_run.add_argument(
        "--source",
        choices=[SOURCE_MANUAL, SOURCE_SCHEDULED],
        default=SOURCE_SCHEDULED,
    )

    args = parser.parse_args(argv)
    if args.cmd == "start":
        return _cmd_start(args)
    if args.cmd == "run":
        return _cmd_run(args)
    parser.error(f"unknown subcommand {args.cmd!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
