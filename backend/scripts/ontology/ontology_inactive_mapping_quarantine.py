"""Audit and optionally quarantine outputs from inactive ontology mappings."""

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
from backend.models.knowledge.entities import Entity, EntityRelationship  # noqa: F401
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim  # noqa: F401
from backend.models.knowledge.ontology_relationship_contributions import (  # noqa: F401
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.tabular_ontology import (  # noqa: F401
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection  # noqa: F401
from backend.modules.ontology.tabular_mapping.sources.inactive_quarantine import (
    quarantine_inactive_mapping_outputs,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine import (
    inactive_mapping_output_health,
)


def inactive_mapping_quarantine_report(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    apply: bool,
    max_details: int,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with inactive ontology outputs found"}

    before = inactive_mapping_output_health(session, project=project, max_details=max_details)
    quarantine = quarantine_inactive_mapping_outputs(
        session,
        project=project,
        actor_id=actor_id,
        max_details=max_details,
    )
    after = inactive_mapping_output_health(session, project=project, max_details=max_details)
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
        "options": {"apply": apply, "max_details": max_details},
        "before": before,
        "quarantine": quarantine,
        "after": after,
    }


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM entity_tabular_contributions
            WHERE entity_id IS NOT NULL OR relationship_id IS NOT NULL
            GROUP BY project_id
            ORDER BY count(*) DESC, project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = inactive_mapping_quarantine_report(
            session,
            project_id=args.project_id,
            actor_id=args.actor_id,
            apply=args.apply,
            max_details=max(0, args.max_details),
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    if payload.get("error"):
        return 2
    if args.strict:
        after = payload.get("after") or {}
        entity_count = int(after.get("active_entities_from_inactive_mappings") or 0)
        relationship_count = int(after.get("active_relationships_from_inactive_mappings") or 0)
        if entity_count or relationship_count:
            return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--max-details", type=int, default=25)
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
