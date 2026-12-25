"""Audit and optionally quarantine unreadable tabular ontology mapping sources."""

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
from backend.models.events.domain_events import DomainEvent  # noqa: F401
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.files import DataTableFile  # noqa: F401
from backend.models.tables.tabular_ontology import TabularOntologyMapping  # noqa: F401
from backend.models.tables.transactions import DataTableTransaction  # noqa: F401
from backend.modules.ontology.tabular_mapping.sources.health import (
    deactivate_unreadable_active_mappings,
    project_active_mapping_source_health,
)


def tabular_source_health_report(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    deactivate_unreadable: bool,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active tabular mappings found"}
    before = project_active_mapping_source_health(session, project=project)
    deactivation = None
    after = before
    if deactivate_unreadable:
        deactivation = deactivate_unreadable_active_mappings(
            session,
            project=project,
            actor_id=actor_id,
        )
        session.commit()
        after = project_active_mapping_source_health(session, project=project)
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "options": {"deactivate_unreadable": deactivate_unreadable},
        "before": before,
        "deactivation": deactivation,
        "after": after,
    }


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
        payload = tabular_source_health_report(
            session,
            project_id=args.project_id,
            actor_id=args.actor_id,
            deactivate_unreadable=args.deactivate_unreadable,
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    if payload.get("error"):
        return 2
    after = payload.get("after") or {}
    if after.get("unreadable_mappings") or after.get("unknown_mappings"):
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--deactivate-unreadable", action="store_true")
    parser.add_argument("--statement-timeout-ms", type=int, default=300_000)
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
