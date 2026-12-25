"""Backfill contract provenance for protected accepted review decisions."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.access.users import User  # noqa: F401
from backend.models.knowledge.identity_resolution import (  # noqa: F401
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.maintenance.provenance_backfill import (
    backfill_review_decision_resolution_provenance,
)


def provenance_backfill_report(
    session: Session,
    *,
    project_id: uuid.UUID,
    apply: bool,
) -> dict[str, Any]:
    project = session.get(Project, project_id)
    if project is None:
        return {"project": None, "error": "project not found"}
    result = backfill_review_decision_resolution_provenance(
        session,
        project=project,
        dry_run=not apply,
    )
    if apply:
        session.commit()
    else:
        session.rollback()
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "options": {"apply": apply},
        "backfill": result,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = provenance_backfill_report(
            session,
            project_id=args.project_id,
            apply=args.apply,
    )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return _exit_code(payload, apply=args.apply, strict=args.strict)


def _exit_code(payload: dict[str, Any], *, apply: bool, strict: bool) -> int:
    if payload.get("error"):
        return 2
    if not strict:
        return 0
    backfill = payload.get("backfill") or {}
    decision_count = int(backfill.get("decision_count") or 0)
    candidate_count = int(backfill.get("candidate_count") or 0)
    if not apply and decision_count:
        return 2
    if apply and candidate_count < decision_count:
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _json_default(value: Any) -> str:
    if isinstance(value, uuid.UUID | datetime | date):
        return str(value)
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
