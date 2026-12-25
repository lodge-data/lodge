"""Audit and prune unretained ontology resolution review decisions."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.knowledge.entity_resolution_decisions import (
    EntityResolutionDecision,  # noqa: F401
)
from backend.models.knowledge.identity_resolution import EntityResolutionContract  # noqa: F401
from backend.modules.ontology.resolution.maintenance.decision_retention import (
    prune_unretained_review_decisions,
)


def resolution_decision_retention_report(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    apply: bool,
    batch_size: int,
    max_batches: int | None,
) -> dict[str, Any]:
    result = prune_unretained_review_decisions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        dry_run=not apply,
        batch_size=batch_size,
        max_batches=max_batches,
    )
    if apply:
        session.commit()
    else:
        session.rollback()
    return {
        "options": {
            "apply": apply,
            "tenant_id": str(tenant_id) if tenant_id else None,
            "project_id": str(project_id) if project_id else None,
            "batch_size": batch_size,
            "max_batches": max_batches,
        },
        "result": {
            "candidate_decisions": result.candidate_decisions,
            "decisions_pruned": result.decisions_pruned,
            "batches": result.batches,
            "protected_review_decisions": result.protected_review_decisions,
            "policy_retained_review_decisions": result.policy_retained_review_decisions,
            "dry_run": result.dry_run,
        },
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = resolution_decision_retention_report(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            apply=args.apply,
            batch_size=max(1, args.batch_size),
            max_batches=args.max_batches,
    )
    print(json.dumps(payload, indent=None if args.json else 2))
    unpruned_count = (
        payload["result"]["candidate_decisions"] - payload["result"]["decisions_pruned"]
    )
    if args.strict and unpruned_count > 0:
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--batch-size", type=int, default=50_000)
    parser.add_argument("--max-batches", type=int, default=None)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
