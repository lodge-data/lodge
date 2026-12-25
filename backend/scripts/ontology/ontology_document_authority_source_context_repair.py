"""Reactivate inactive mappings needed for document-authority source context."""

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
from backend.models.documents.documents import Document  # noqa: F401
from backend.models.events.domain_events import DomainEvent  # noqa: F401
from backend.models.knowledge.entities import Entity  # noqa: F401
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.files import DataTableFile  # noqa: F401
from backend.models.tables.tabular_ontology import (  # noqa: F401
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.models.tables.transactions import DataTableTransaction  # noqa: F401
from backend.modules.ontology.document_authority.source_context_repair import (
    repair_document_authority_source_context_mappings,
)


def source_context_repair_report(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    actor_id: uuid.UUID | None,
    apply: bool,
    max_groups: int,
    max_source_rows: int,
    max_details: int,
) -> dict[str, Any]:
    project = session.get(Project, project_id)
    if project is None:
        return {"project": None, "error": "project_not_found"}
    repair = repair_document_authority_source_context_mappings(
        session,
        project=project,
        entity_type_name=entity_type_name,
        namespaces=namespaces,
        actor_id=actor_id,
        apply=apply,
        max_groups=max_groups,
        max_source_rows=max_source_rows,
        max_details=max_details,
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
        "repair": repair,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, args.statement_timeout_ms)}"))
        payload = source_context_repair_report(
            session,
            project_id=args.project_id,
            entity_type_name=args.entity_type,
            namespaces=args.namespace,
            actor_id=args.actor_id,
            apply=args.apply,
            max_groups=max(1, args.max_groups),
            max_source_rows=max(1, args.max_source_rows),
            max_details=max(0, args.max_details),
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    if payload.get("error"):
        return 2
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--entity-type", required=True)
    parser.add_argument("--namespace", action="append", required=True)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--max-groups", type=int, default=1000)
    parser.add_argument("--max-source-rows", type=int, default=100_000)
    parser.add_argument("--max-details", type=int, default=50)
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
