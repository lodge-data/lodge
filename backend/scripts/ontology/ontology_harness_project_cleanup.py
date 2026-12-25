"""Report or delete committed ontology scale-harness projects."""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.ontology.e2e_scale.project_cleanup import (
    HARNESS_PROJECT_NAME_PREFIX,
    HarnessProjectCleanupOptions,
    ontology_harness_project_cleanup_report,
)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        payload = ontology_harness_project_cleanup_report(
            session,
            options=HarnessProjectCleanupOptions(
                apply=args.apply,
                project_ids=tuple(args.project_id),
                name_prefix=args.name_prefix,
                limit=args.limit,
                include_counts=not args.skip_counts,
            ),
        )
    print(json.dumps(payload, indent=None if args.json else 2))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Delete matching harness projects. Omit for dry-run reporting.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Required with --apply when no --project-id is supplied.",
    )
    parser.add_argument(
        "--project-id",
        action="append",
        type=uuid.UUID,
        default=[],
        help=(
            "Restrict cleanup to a specific project id. The project must still match --name-prefix."
        ),
    )
    parser.add_argument("--name-prefix", default=HARNESS_PROJECT_NAME_PREFIX)
    parser.add_argument("--limit", type=_non_negative_int, default=None)
    parser.add_argument("--skip-counts", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.apply and not args.project_id and not args.all:
        parser.error("--apply without --project-id requires --all")
    return args


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("value must be non-negative")
    return parsed


if __name__ == "__main__":
    raise SystemExit(main())
