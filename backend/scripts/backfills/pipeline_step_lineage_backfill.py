"""Backfill pipeline ``runs`` lineage and retire redundant pipeline output edges."""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.registry import register_models
from backend.modules.ontology.lineage_maintenance.pipeline_steps import (
    backfill_pipeline_step_lineage,
)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    register_models()
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        result = backfill_pipeline_step_lineage(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            dry_run=not args.apply,
            batch_size=args.batch_size,
        )
        if not args.apply:
            session.rollback()
    payload = {
        "options": {
            "apply": args.apply,
            "tenant_id": str(args.tenant_id) if args.tenant_id else None,
            "project_id": str(args.project_id) if args.project_id else None,
            "batch_size": args.batch_size,
        },
        "result": {
            "runs_scanned": result.runs_scanned,
            "runs_edges_recorded": result.runs_edges_recorded,
            "produces_edges_retired": result.produces_edges_retired,
            "dry_run": result.dry_run,
        },
    }
    print(json.dumps(payload, indent=None if args.json else 2))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
