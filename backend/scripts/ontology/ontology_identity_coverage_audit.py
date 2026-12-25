"""Identity-claim coverage and resolution accuracy audit for large projects."""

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
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.events.domain_events import DomainEvent  # noqa: F401
from backend.models.knowledge.identity_resolution import EntityResolutionContract  # noqa: F401
from backend.models.knowledge.ontology_entity_contributions import (
    OntologyEntityContribution,  # noqa: F401
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode  # noqa: F401
from backend.models.projects.projects import Project  # noqa: F401
from backend.models.tables.tabular_ontology import TabularOntologyMapping  # noqa: F401
from backend.modules.ontology.identity_resolution.auditing.accuracy_audit import (
    collect_identity_resolution_accuracy_audit,
)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, args.statement_timeout_ms)}"))
        payload = collect_identity_resolution_accuracy_audit(
            session,
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            entity_type_names=args.entity_type,
            repair_source_identity_definitions=args.repair_source_identity_definitions,
            sync_source_defined_contracts=args.sync_source_defined_contracts,
            backfill_source_claims=args.backfill_source_claims,
            document_claim_gap_severity=args.document_claim_gap_severity,
            sample_size=max(0, args.sample_size),
        )
        if args.rollback:
            session.rollback()
            payload.setdefault("options", {})["rolled_back"] = True
        else:
            session.commit()
            payload.setdefault("options", {})["rolled_back"] = False
    if args.json:
        print(json.dumps(payload, default=_json_default, separators=(",", ":"), sort_keys=True))
    else:
        print(json.dumps(payload, indent=2, default=_json_default, sort_keys=True))
    if payload.get("error"):
        return 2
    if args.strict and payload.get("gate_status") != "pass":
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--tenant-id", type=uuid.UUID, default=None)
    parser.add_argument("--entity-type", action="append", default=None)
    parser.add_argument("--sample-size", type=int, default=5)
    parser.add_argument("--repair-source-identity-definitions", action="store_true")
    parser.add_argument("--sync-source-defined-contracts", action="store_true")
    parser.add_argument("--backfill-source-claims", action="store_true")
    parser.add_argument(
        "--document-claim-gap-severity",
        choices=("info", "warning", "error"),
        default="info",
        help=(
            "Severity for missing entity-unique claims on document-origin entities. "
            "Use error for production-readiness gates over unstructured corpora."
        ),
    )
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
