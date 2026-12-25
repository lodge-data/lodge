"""Audit and prune tabular property provenance for compact contracts."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.knowledge.entities import Entity  # noqa: F401
from backend.models.knowledge.identity_resolution import EntityResolutionContract  # noqa: F401
from backend.models.knowledge.ontology_property_provenance import (
    OntologyPropertyProvenance,  # noqa: F401
)
from backend.modules.ontology.property_provenance.retention import (
    PropertyProvenancePruneResult,
    prune_tabular_property_provenance_for_compact_contracts,
)


def property_provenance_retention_report(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    apply: bool,
    batch_size: int,
    max_batches: int | None,
) -> dict[str, Any]:
    if apply:
        result = _apply_with_batch_commits(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            batch_size=batch_size,
            max_batches=max_batches,
        )
    else:
        result = prune_tabular_property_provenance_for_compact_contracts(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            dry_run=True,
            batch_size=batch_size,
            max_batches=max_batches,
        )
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
            "candidate_rows": result.candidate_rows,
            "rows_pruned": result.rows_pruned,
            "batches": result.batches,
            "dry_run": result.dry_run,
        },
    }


def _apply_with_batch_commits(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    batch_size: int,
    max_batches: int | None,
) -> PropertyProvenancePruneResult:
    rows_pruned = 0
    batches = 0
    candidate_rows: int | None = None
    while max_batches is None or batches < max_batches:
        result = prune_tabular_property_provenance_for_compact_contracts(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            dry_run=False,
            batch_size=batch_size,
            max_batches=1,
        )
        if candidate_rows is None:
            candidate_rows = result.candidate_rows
        if result.rows_pruned == 0:
            session.rollback()
            break
        session.commit()
        rows_pruned += result.rows_pruned
        batches += result.batches
        if result.rows_pruned < batch_size:
            break
    return PropertyProvenancePruneResult(
        candidate_rows=candidate_rows or 0,
        rows_pruned=rows_pruned,
        batches=batches,
        dry_run=False,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = property_provenance_retention_report(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            apply=args.apply,
            batch_size=max(1, args.batch_size),
            max_batches=args.max_batches,
        )
    print(json.dumps(payload, indent=None if args.json else 2))
    unpruned_count = payload["result"]["candidate_rows"] - payload["result"]["rows_pruned"]
    if args.strict and unpruned_count > 0:
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--batch-size", type=int, default=100_000)
    parser.add_argument("--max-batches", type=int, default=None)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
