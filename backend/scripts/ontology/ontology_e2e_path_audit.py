"""Read-only audit of the full ontology path for a live-sized project."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime
from typing import Any

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.knowledge.entities import Entity, EntityRelationship  # noqa: F401
from backend.models.knowledge.identity_resolution import (  # noqa: F401
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_entity_contributions import (
    OntologyEntityContribution,  # noqa: F401
)
from backend.models.knowledge.ontology_relationship_contributions import (  # noqa: F401
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,  # noqa: F401
)
from backend.models.projects.projects import Project  # noqa: F401
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.tabular_ontology import (  # noqa: F401
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection  # noqa: F401
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        payload = collect_ontology_e2e_path_audit(
            session,
            project_id=args.project_id,
            sample_size=max(0, args.sample_size),
            limit=max(1, args.limit),
            statement_timeout_ms=args.statement_timeout_ms,
            max_stage_seconds=args.max_stage_seconds,
        )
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
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--sample-size", type=int, default=5)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
    parser.add_argument(
        "--max-stage-seconds",
        action="append",
        default=[],
        metavar="STAGE=SECONDS",
        help="Fail the audit when a top-level audit stage exceeds the supplied budget.",
    )
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    args.max_stage_seconds = _parse_budget_args(args.max_stage_seconds)
    return args


def _parse_budget_args(values: list[str]) -> dict[str, float]:
    budgets: dict[str, float] = {}
    for value in values:
        stage_name, separator, raw_budget = value.partition("=")
        if not separator or not stage_name or not raw_budget:
            raise SystemExit(f"invalid budget {value!r}; expected STAGE=NUMBER")
        try:
            budget = float(raw_budget)
        except ValueError as exc:
            raise SystemExit(f"invalid numeric budget {value!r}") from exc
        if budget < 0:
            raise SystemExit(f"invalid negative budget {value!r}")
        budgets[stage_name] = budget
    return budgets


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
