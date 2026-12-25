"""Sync source-defined semantic fact lifts and optionally re-materialize mappings."""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.models.access.users import User  # noqa: F401
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.events.domain_events import DomainEvent  # noqa: F401
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.tabular_ontology import TabularOntologyMapping  # noqa: F401
from backend.modules.ontology.identity_resolution.types import _normalize_key
from backend.modules.ontology.semantic_fact_lift.source_sync import (
    source_defined_semantic_fact_lift_candidates,
    sync_source_defined_semantic_fact_lifts_for_mapping,
)


def sync_project_semantic_fact_lifts(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    entity_types: list[str] | None,
    mapping_ids: list[uuid.UUID] | None,
    max_mappings: int | None,
    actor_id: uuid.UUID | None,
    materialize: bool,
    project_existing: bool,
    allow_stale_schema: bool,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active tabular mappings found"}
    candidates = source_defined_semantic_fact_lift_candidates(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=[_normalize_key(item) for item in entity_types or []],
        mapping_ids=mapping_ids or [],
        limit=max_mappings,
    )
    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for mapping in candidates:
        started = time.perf_counter()
        try:
            result = sync_source_defined_semantic_fact_lifts_for_mapping(
                session,
                mapping=mapping,
                tenant_id=project.tenant_id,
                actor_id=actor_id,
                materialize=materialize,
                project_existing=project_existing,
                allow_stale_schema=allow_stale_schema,
            )
            row = result.to_dict()
            row["duration_sec"] = round(time.perf_counter() - started, 3)
            if result.status in {"error", "materialization_failed"}:
                session.rollback()
                row["rolled_back"] = True
                rows.append(row)
                failures.append(row)
                continue
            session.commit()
            rows.append(row)
        except Exception as exc:  # pragma: no cover - operator resilience
            session.rollback()
            failure = {
                "mapping_id": str(mapping.id),
                "datatable_id": str(mapping.datatable_id),
                "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
                "status": "error",
                "reason": str(exc),
                "duration_sec": round(time.perf_counter() - started, 3),
            }
            rows.append(failure)
            failures.append(failure)
    status_counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "options": {
            "materialize": materialize,
            "project_existing": project_existing,
            "allow_stale_schema": allow_stale_schema,
        },
        "status": "completed" if not failures else "completed_with_errors",
        "status_counts": status_counts,
        "failures": failures,
        "mappings": rows,
    }


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM tabular_ontology_mappings
            WHERE status = 'active'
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
        payload = sync_project_semantic_fact_lifts(
            session,
            project_id=args.project_id,
            entity_types=args.entity_type,
            mapping_ids=args.mapping_id,
            max_mappings=args.max_mappings,
            actor_id=args.actor_id,
            materialize=args.materialize,
            project_existing=args.project_existing,
            allow_stale_schema=args.allow_stale_schema,
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return 0 if not payload.get("failures") and not payload.get("error") else 2


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--entity-type", action="append", default=None)
    parser.add_argument("--mapping-id", action="append", type=uuid.UUID, default=None)
    parser.add_argument("--max-mappings", type=int, default=None)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument(
        "--project-existing",
        action="store_true",
        help="Project semantic lifts from existing fact entities instead of rereading table rows.",
    )
    parser.add_argument("--allow-stale-schema", action="store_true")
    parser.add_argument("--statement-timeout-ms", type=int, default=600_000)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.materialize and args.project_existing:
        parser.error("--materialize and --project-existing are mutually exclusive")
    return args


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
