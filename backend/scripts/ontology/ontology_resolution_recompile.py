"""Apply current resolution contracts across a project.

This is the commit-capable companion to ``ontology_resolution_scale_harness``.
Use the harness first for rollback-only profiling, then use this script to
replace stale historical runs with current aggregate-first behavior.
"""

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
from backend.models.knowledge.entity_resolution_decisions import (  # noqa: F401
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun  # noqa: F401
from backend.models.knowledge.ontology_entity_contributions import (
    OntologyEntityContribution,  # noqa: F401
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode  # noqa: F401
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping  # noqa: F401
from backend.modules.ontology.identity_resolution.contracts import (
    ensure_default_resolution_contracts_for_project,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.runs.run_maintenance import (
    record_committed_identity_resolution_run_table_maintenance,
)
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contracts_for_project,
)
from backend.modules.ontology.identity_resolution.types import _normalize_key
from backend.modules.ontology.tabular_mapping.sources.composite_key_repair import (
    apply_source_defined_composite_key_disambiguators,
)


def recompile_project_resolution(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    entity_types: list[str] | None,
    max_entity_types: int | None,
    apply_auto_merge: bool,
    activate_revisions: bool,
    sync_source_defined_contracts: bool,
    sync_default_contracts: bool = True,
    actor_id: uuid.UUID | None = None,
    source_composite_key_disambiguators: list[str] | None = None,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active entities found"}
    selected_types = [_normalize_key(item) for item in entity_types or []]
    source_repairs = _apply_source_composite_key_repairs(
        session,
        project=project,
        raw_repairs=source_composite_key_disambiguators or [],
    )
    synced_contracts = _sync_source_contracts(
        session,
        project=project,
        selected_types=selected_types,
        enabled=sync_source_defined_contracts,
        actor_id=actor_id,
    )
    default_contracts = _sync_default_contracts(
        session,
        project=project,
        selected_types=selected_types,
        enabled=sync_default_contracts,
        actor_id=actor_id,
    )
    session.commit()

    active_types = _active_entity_types(session, project)
    if selected_types:
        active_types = [row for row in active_types if row["entity_type"] in selected_types]
    if max_entity_types is not None:
        active_types = active_types[:max_entity_types]

    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for entity_row in active_types:
        started = time.perf_counter()
        entity_type = str(entity_row["entity_type"])
        try:
            result = run_contract_resolution(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=entity_type,
                actor_id=actor_id,
                apply_auto_merge=apply_auto_merge,
            )
            activated_revision = None
            if activate_revisions and result.graph_revision is not None:
                activated_revision = activate_entity_graph_revision(
                    session,
                    revision_id=result.graph_revision.id,
                    tenant_id=project.tenant_id,
                    actor_id=actor_id,
                )
            session.commit()
            record_committed_identity_resolution_run_table_maintenance(
                session,
                run=result.run,
            )
            rows.append(
                {
                    "entity_type": entity_type,
                    "active_entities": int(entity_row["count"]),
                    "status": "completed",
                    "duration_sec": round(time.perf_counter() - started, 3),
                    "run_id": str(result.run.id),
                    "counts": dict(result.run.counts or {}),
                    "graph_revision_id": (
                        str(result.graph_revision.id) if result.graph_revision else None
                    ),
                    "activated_revision_id": (
                        str(activated_revision.id) if activated_revision else None
                    ),
                }
            )
        except Exception as exc:  # pragma: no cover - defensive operator guard
            session.rollback()
            failure = {"entity_type": entity_type, "reason": str(exc)}
            failures.append(failure)
            rows.append(
                {
                    "entity_type": entity_type,
                    "active_entities": int(entity_row["count"]),
                    "status": "error",
                    "duration_sec": round(time.perf_counter() - started, 3),
                    "error": str(exc),
                }
            )
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": project.name,
        },
        "options": {
            "apply_auto_merge": apply_auto_merge,
            "activate_revisions": activate_revisions,
            "source_defined_contract_sync": sync_source_defined_contracts,
            "source_defined_contracts_synced": len(synced_contracts),
            "default_contract_sync": sync_default_contracts,
            "default_contracts_synced": len(default_contracts),
            "source_composite_key_repairs": len(source_repairs),
        },
        "source_composite_key_repairs": source_repairs,
        "status": "completed" if not failures else "completed_with_errors",
        "failures": failures,
        "entity_types": rows,
    }


def _sync_source_contracts(
    session: Session,
    *,
    project: Project,
    selected_types: list[str],
    enabled: bool,
    actor_id: uuid.UUID | None,
) -> list[Any]:
    if not enabled:
        return []
    if not selected_types:
        return ensure_source_defined_resolution_contracts_for_project(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=actor_id,
        )
    synced = []
    for entity_type in selected_types:
        synced.extend(
            ensure_source_defined_resolution_contracts_for_project(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                actor_id=actor_id,
                entity_type_name=entity_type,
            )
        )
    return synced


def _sync_default_contracts(
    session: Session,
    *,
    project: Project,
    selected_types: list[str],
    enabled: bool,
    actor_id: uuid.UUID | None,
) -> list[Any]:
    if not enabled:
        return []
    if not selected_types:
        return ensure_default_resolution_contracts_for_project(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=actor_id,
        )
    synced = []
    for entity_type in selected_types:
        synced.extend(
            ensure_default_resolution_contracts_for_project(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                actor_id=actor_id,
                entity_type_name=entity_type,
            )
        )
    return synced


def _apply_source_composite_key_repairs(
    session: Session,
    *,
    project: Project,
    raw_repairs: list[str],
) -> list[dict[str, Any]]:
    repairs: list[dict[str, Any]] = []
    for raw in raw_repairs:
        mapping_id, property_paths = _parse_source_composite_key_repair(raw)
        repairs.append(
            apply_source_defined_composite_key_disambiguators(
                session,
                mapping_id=mapping_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                property_paths=property_paths,
                dry_run=False,
                sync_contract=False,
            )
        )
    session.flush()
    return repairs


def _parse_source_composite_key_repair(raw: str) -> tuple[uuid.UUID, list[str]]:
    mapping_text, separator, paths_text = raw.partition(":")
    if not separator:
        raise ValueError("source composite-key repair must be MAPPING_ID:PROPERTY_PATH")
    try:
        mapping_id = uuid.UUID(mapping_text.strip())
    except ValueError as exc:
        raise ValueError(f"invalid mapping id in source composite-key repair: {raw!r}") from exc
    paths = [item.strip() for item in paths_text.split(",") if item.strip()]
    if not paths:
        raise ValueError(f"no property paths supplied for mapping {mapping_id}")
    return mapping_id, paths


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM entities
            WHERE archived_at IS NULL
            GROUP BY project_id
            ORDER BY count(*) DESC, project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def _active_entity_types(session: Session, project: Project) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            SELECT e.entity_type, count(*)::bigint AS row_count
            FROM entities e
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
            GROUP BY e.entity_type
            ORDER BY row_count DESC, e.entity_type ASC
            """
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id},
    ).all()
    return [{"entity_type": row.entity_type, "count": int(row.row_count)} for row in rows]


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_engine(settings.database_url.replace("+asyncpg", ""), pool_pre_ping=True)
    with Session(engine) as session:
        session.execute(text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}"))
        payload = recompile_project_resolution(
            session,
            project_id=args.project_id,
            entity_types=args.entity_type,
            max_entity_types=args.max_entity_types,
            apply_auto_merge=not args.no_auto_merge,
            activate_revisions=args.activate_revisions,
            sync_source_defined_contracts=not args.skip_source_defined_contract_sync,
            sync_default_contracts=not args.skip_default_contract_sync,
            actor_id=args.actor_id,
            source_composite_key_disambiguators=args.source_composite_key_disambiguator,
        )
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return 0 if not payload.get("failures") and not payload.get("error") else 2


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--entity-type", action="append", default=None)
    parser.add_argument("--max-entity-types", type=int, default=None)
    parser.add_argument("--actor-id", type=uuid.UUID, default=None)
    parser.add_argument("--no-auto-merge", action="store_true")
    parser.add_argument("--activate-revisions", action="store_true")
    parser.add_argument("--skip-source-defined-contract-sync", action="store_true")
    parser.add_argument("--skip-default-contract-sync", action="store_true")
    parser.add_argument(
        "--source-composite-key-disambiguator",
        action="append",
        default=[],
        metavar="MAPPING_ID:PROPERTY_PATH[,PROPERTY_PATH...]",
        help=(
            "Persistently append declared source property paths to a mapping's "
            "source-defined composite key before recompiling resolution."
        ),
    )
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
