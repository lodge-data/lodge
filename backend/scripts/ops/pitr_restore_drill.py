"""PITR restore-drill CLI.

The host-side bash template at ``scripts/dr-pitr-drill.sh`` handles
the docker + wal-g orchestration that's too deployment-specific to
live in Python. This CLI bookends the bash flow with two structured
operations:

- ``start``   inserts a ``status='running'`` drill row and prints
              the drill UUID for the bash script to capture.
- ``verify``  connects to the freshly-restored isolated database,
              runs every verification check, and finalizes the
              drill row.

Default invocation runs both phases in one shot for operators who
prefer a single command:

    python -m backend.scripts.ops.pitr_restore_drill verify \
        --target-url postgresql://postgres@127.0.0.1:5433/lodge

Or split across the bash flow:

    DRILL_ID=$(python -m backend.scripts.ops.pitr_restore_drill start)
    # ... operator orchestrates docker + wal-g + recovery ...
    python -m backend.scripts.ops.pitr_restore_drill verify \
        --drill-id "$DRILL_ID" \
        --target-url postgresql://postgres@127.0.0.1:5433/lodge

The verify subcommand exits 0 on a passed drill, 1 on any failed
check, and 2 on a drill-id / engine-level error so cron's
failure-mail covers both unhappy modes distinctly.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from typing import Optional

from sqlmodel import Session, create_engine

import backend.core.ops.pitr_drill as pitr_drill
from backend.config import settings
from backend.models.operations.pitr_restore_drills import SOURCE_MANUAL, SOURCE_SCHEDULED

logger = logging.getLogger("pitr_restore_drill")


def _engine():
    return create_engine(settings.database_url, pool_pre_ping=True)


def _cmd_start(args: argparse.Namespace) -> int:
    # argparse's choices=[...] already gates --source; the wrapper
    # raises ValueError on anything unexpected. No redundant check
    # here.
    with Session(_engine()) as session:
        row = pitr_drill.record_drill_start(
            session,
            actor_user_id=None,  # host-script invocations have no user identity
            source=args.source,
        )
    print(str(row.id))
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    drill_id: Optional[uuid.UUID]
    # Single session that wraps both the optional auto-start and the
    # finalize so the row's lifecycle stays in one transaction window.
    with Session(_engine()) as session:
        if args.drill_id:
            try:
                drill_id = uuid.UUID(args.drill_id)
            except ValueError:
                logger.error("--drill-id is not a valid UUID")
                return 2
        else:
            # No drill id supplied → auto-create one so a single-shot
            # verify call still produces a row.
            row = pitr_drill.record_drill_start(
                session,
                actor_user_id=None,
                source=args.source,
            )
            drill_id = row.id

        pitr_drill.record_drill_progress(
            session,
            drill_id,
            phase="verifying",
            message="Restored database is online; running Lodge verification checks.",
        )
        result = pitr_drill.verify_restored_database(args.target_url)
        pitr_drill.record_drill_finish(session, drill_id, result=result)

    payload = {
        "drill_id": str(drill_id),
        "passed": result.passed,
        "alembic_revision": result.alembic_revision,
        "user_count": result.user_count,
        "project_count": result.project_count,
        "document_count": result.document_count,
        "checks": [{"name": c.name, "passed": c.passed, "detail": c.detail} for c in result.checks],
        "error": result.error,
    }
    print(json.dumps(payload, indent=2, default=str))

    if result.error and not result.checks:
        return 2  # engine-level failure, drill never reached the gates
    return 0 if result.passed else 1


def _cmd_progress(args: argparse.Namespace) -> int:
    try:
        drill_id = uuid.UUID(args.drill_id)
    except ValueError:
        logger.error("--drill-id is not a valid UUID")
        return 2
    with Session(_engine()) as session:
        pitr_drill.record_drill_progress(
            session,
            drill_id,
            phase=args.phase,
            message=args.message,
        )
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(
        prog="python -m backend.scripts.ops.pitr_restore_drill",
        description="Lodge PITR restore-drill recorder + verifier.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="Insert a 'running' drill row and print the drill_id.")
    p_start.add_argument(
        "--source",
        choices=[SOURCE_MANUAL, SOURCE_SCHEDULED],
        default=SOURCE_SCHEDULED,
        help="Drill source (default: scheduled — host scripts are scheduled).",
    )

    p_verify = sub.add_parser(
        "verify",
        help="Verify the restored isolated database and finalize the drill row.",
    )
    p_verify.add_argument(
        "--target-url",
        required=True,
        help="postgresql:// URL of the restored isolated database to verify.",
    )
    p_verify.add_argument(
        "--drill-id",
        help=(
            "Existing drill UUID (from `start`). If omitted, a new drill row "
            "is created so single-shot invocations still produce a record."
        ),
    )
    p_verify.add_argument(
        "--source",
        choices=[SOURCE_MANUAL, SOURCE_SCHEDULED],
        default=SOURCE_SCHEDULED,
        help="Source for an auto-created drill (only used without --drill-id).",
    )

    p_progress = sub.add_parser(
        "progress",
        help="Update an existing drill row with an operator-facing progress checkpoint.",
    )
    p_progress.add_argument("--drill-id", required=True, help="Existing drill UUID.")
    p_progress.add_argument(
        "--phase",
        required=True,
        help="Short machine-readable phase, e.g. backup_fetch or verifying.",
    )
    p_progress.add_argument(
        "--message",
        required=True,
        help="Short operator-facing status message.",
    )

    args = parser.parse_args(argv)
    if args.cmd == "start":
        return _cmd_start(args)
    if args.cmd == "verify":
        return _cmd_verify(args)
    if args.cmd == "progress":
        return _cmd_progress(args)
    parser.error(f"unknown subcommand {args.cmd!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
