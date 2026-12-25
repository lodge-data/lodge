"""Run canonical ontology maintenance for a project."""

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
from backend.models.knowledge.entities import Entity, EntityRelationship  # noqa: F401
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.pipelines.pipeline_runs import PipelineRun  # noqa: F401
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.files import DataTableFile  # noqa: F401
from backend.models.tables.tabular_ontology import TabularOntologyMapping  # noqa: F401
from backend.models.tables.transactions import DataTableTransaction  # noqa: F401
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection  # noqa: F401
from backend.modules.ontology.project_ontology.maintenance import run_project_ontology_maintenance


def ontology_project_maintenance_report(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    apply: bool,
    quarantine_unrecoverable: bool,
    force_network_projection: bool,
    max_details: int,
    max_refresh_mappings: int | None,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active ontology state found"}
    return run_project_ontology_maintenance(
        session,
        project=project,
        actor_id=actor_id,
        apply=apply,
        quarantine_unrecoverable=quarantine_unrecoverable,
        force_network_projection=force_network_projection,
        max_details=max_details,
        max_refresh_mappings=max_refresh_mappings,
    )


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM tabular_ontology_mappings
            GROUP BY project_id
            ORDER BY count(*) FILTER (WHERE status = 'active') DESC,
                     count(*) DESC,
                     project_id ASC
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
        payload = ontology_project_maintenance_report(
            session,
            project_id=args.project_id,
            actor_id=args.actor_id,
            apply=args.apply,
            quarantine_unrecoverable=args.quarantine_unrecoverable,
            force_network_projection=args.force_network_projection,
            max_details=max(0, args.max_details),
            max_refresh_mappings=args.max_refresh_mappings,
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    if payload.get("error"):
        return 2
    if args.strict and payload.get("status") != "clean":
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--quarantine-unrecoverable", action="store_true")
    parser.add_argument("--force-network-projection", action="store_true")
    parser.add_argument("--max-details", type=int, default=100)
    parser.add_argument("--max-refresh-mappings", type=int, default=None)
    parser.add_argument("--statement-timeout-ms", type=int, default=3_600_000)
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
