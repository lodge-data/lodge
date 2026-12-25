"""Read-only ontology scale probe for large local projects."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

import backend.modules.ontology.scale_probe.diagnostics as scale_probe_diagnostics
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
    project_active_entity_graph_revision_pointer,
)
from backend.modules.ontology.e2e_path_audit.revision_counts import revision_count_payload
from backend.modules.ontology.e2e_scale.gates import (
    OntologyE2EScaleGateConfig,
    storage_budget_failures,
    storage_health_failures,
)
from backend.modules.ontology.e2e_scale.storage import storage_footprint
from backend.modules.ontology.identifier_claims.source_defined_health import (
    duplicate_source_defined_claim_findings,
    duplicate_source_defined_claim_health,
)
from backend.modules.ontology.identity_resolution.duplicates.duplicate_blocks import (
    active_contract_lookup,
    duplicate_identifier_blocks,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.scale_probe.projection_health import projection_health_payload
from backend.scripts.ontology.ontology_cli_db import (
    connection_capacity_error_payload,
    create_ontology_cli_engine,
)
from backend.scripts.ontology.ontology_scale_probe_args import (
    has_storage_budgets,
    parse_budget_args,
    parse_ratio_budget_args,
)


def collect_probe(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    include_storage: bool = False,
    storage_gate_config: OntologyE2EScaleGateConfig | None = None,
) -> dict[str, Any]:
    session.execute(text("SET TRANSACTION READ ONLY"))
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active entities found"}

    active_revision = _active_revision(session, project)
    projection_health = projection_health_payload(
        session,
        active_revision_id=active_revision.id if active_revision is not None else None,
        project=project,
    )
    contract_lookup = active_contract_lookup(session, project)
    duplicate_blocks = duplicate_identifier_blocks(
        session,
        project,
        contract_lookup=contract_lookup,
    )
    source_defined_claim_health = duplicate_source_defined_claim_health(
        session,
        project=project,
        limit=25,
    )
    source_defined_claim_findings = duplicate_source_defined_claim_findings(
        source_defined_claim_health
    )
    active_entity_count = _active_entity_count(session, project)
    active_revision_health_failures = _active_revision_health_failures(
        active_entities=active_entity_count,
        active_revision=active_revision,
    )
    project_revision_pointer = project_active_entity_graph_revision_pointer(project)

    payload: dict[str, Any] = {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": getattr(project, "name", None),
            "active_entity_graph_revision_id": _revision_id(active_revision),
            "project_active_entity_graph_revision_id": (
                str(project_revision_pointer) if project_revision_pointer is not None else None
            ),
        },
        "entities": {
            "active": active_entity_count,
            "by_type_top": _active_entity_type_counts(session, project, limit=25),
        },
        "relationships": {
            "raw_rows": _relationship_count(session, project),
            "projection_eligible_rows": projection_health.relationship_count,
            "projection_latest_updated_at": (
                projection_health.latest_relationship_updated_at
            ),
            "archived_endpoint_rows_recovered_by_revision": _revision_recovered_edge_count(
                session,
                project,
                active_revision_id=active_revision.id if active_revision is not None else None,
            ),
        },
        "identifier_claims": {
            "total_active": _active_claim_count(session, project),
            "duplicate_blocks_top": duplicate_blocks[:25],
            "duplicate_blocks_by_resolution_risk": (
                scale_probe_diagnostics.duplicate_identifier_risk_summary(duplicate_blocks)
            ),
            "duplicate_blocks_by_actionability": (
                scale_probe_diagnostics.duplicate_identifier_actionability_summary(duplicate_blocks)
            ),
            "source_defined_duplicate_active_claims": source_defined_claim_health,
        },
        "source_defined_claim_health_findings": source_defined_claim_findings,
        "active_revision": _revision_payload(session, active_revision),
        "active_revision_health_failures": active_revision_health_failures,
        "projection": projection_health.projection,
        "projection_health_failures": projection_health.failures,
    }
    if include_storage or has_storage_budgets(storage_gate_config):
        storage = storage_footprint(session)
        payload["storage"] = storage
        payload["storage_health_findings"] = list(storage.get("health_findings") or [])
        payload["largest_tables"] = list(storage.get("top_tables") or [])
        payload["largest_indexes"] = list(storage.get("top_indexes") or [])
        if storage_gate_config is not None:
            payload["storage_budget_failures"] = storage_budget_failures(
                storage=storage,
                config=storage_gate_config,
            )
        payload["storage_health_failures"] = storage_health_failures(storage=storage)
    payload["gate_status"] = (
        "fail"
        if payload.get("storage_budget_failures")
        or source_defined_claim_findings
        or active_revision_health_failures
        or projection_health.failures
        or payload.get("storage_health_failures")
        else "pass"
    )
    return payload


def _active_revision_health_failures(
    *,
    active_entities: int,
    active_revision: EntityGraphRevision | None,
) -> list[str]:
    if active_entities <= 0 or active_revision is not None:
        return []
    return ["project has active entities but no active entity graph revision"]


def _revision_id(revision: EntityGraphRevision | None) -> str | None:
    return str(revision.id) if revision is not None else None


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
    if row is None:
        return None
    return session.get(Project, row[0])


def _active_revision(session: Session, project: Project) -> EntityGraphRevision | None:
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    if active_revision_id is None:
        return None
    return session.get(EntityGraphRevision, active_revision_id)


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def _base_params(project: Project) -> dict[str, object]:
    return {"project_id": project.id, "tenant_id": project.tenant_id}


def _active_entity_count(session: Session, project: Project) -> int:
    stmt = select(func.count(col(Entity.id))).where(
        col(Entity.project_id) == project.id,
        col(Entity.archived_at).is_(None),
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == project.tenant_id)
    return int(session.exec(stmt).one() or 0)


def _relationship_count(session: Session, project: Project) -> int:
    stmt = select(func.count(col(EntityRelationship.id))).where(
        col(EntityRelationship.project_id) == project.id
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityRelationship.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityRelationship.tenant_id) == project.tenant_id)
    return int(session.exec(stmt).one() or 0)


def _active_claim_count(session: Session, project: Project) -> int:
    stmt = select(func.count(col(EntityIdentifierClaim.id))).where(
        col(EntityIdentifierClaim.project_id) == project.id,
        col(EntityIdentifierClaim.revoked_at).is_(None),
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == project.tenant_id)
    return int(session.exec(stmt).one() or 0)


def _active_entity_type_counts(
    session: Session,
    project: Project,
    *,
    limit: int,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            SELECT e.entity_type, count(*)::bigint AS row_count
            FROM entities e
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
            GROUP BY e.entity_type
            ORDER BY row_count DESC, e.entity_type ASC
            LIMIT :limit
            """
        ),
        {**_base_params(project), "limit": limit},
    ).all()
    return [{"entity_type": row[0], "count": int(row[1])} for row in rows]


def _revision_recovered_edge_count(
    session: Session,
    project: Project,
    *,
    active_revision_id: uuid.UUID | None,
) -> int:
    if active_revision_id is None:
        return 0
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte()},
            archived_endpoint_relationships AS MATERIALIZED (
                SELECT
                    r.id,
                    r.from_entity_id,
                    r.to_entity_id
                FROM entity_relationships r
                JOIN entities original_from ON original_from.id = r.from_entity_id
                JOIN entities original_to ON original_to.id = r.to_entity_id
                WHERE r.project_id = :project_id
                  AND {_tenant_predicate_sql("r")}
                  AND (
                    original_from.archived_at IS NOT NULL
                    OR original_to.archived_at IS NOT NULL
                  )
            ),
            canonicalized_edges AS (
                SELECT
                    r.id,
                    COALESCE(from_m.canonical_entity_id, r.from_entity_id) AS canonical_from_id,
                    COALESCE(to_m.canonical_entity_id, r.to_entity_id) AS canonical_to_id
                FROM archived_endpoint_relationships r
                LEFT JOIN effective_revision_memberships from_m
                  ON from_m.member_entity_id = r.from_entity_id
                LEFT JOIN effective_revision_memberships to_m
                  ON to_m.member_entity_id = r.to_entity_id
            )
            SELECT count(*)::bigint
            FROM canonicalized_edges edge
            JOIN entities canonical_from ON canonical_from.id = edge.canonical_from_id
            JOIN entities canonical_to ON canonical_to.id = edge.canonical_to_id
            WHERE canonical_from.archived_at IS NULL
              AND canonical_to.archived_at IS NULL
              AND edge.canonical_from_id != edge.canonical_to_id
            """
        ),
        {**_base_params(project), "active_revision_id": active_revision_id},
    ).one()
    return int(row[0] or 0)


def _revision_payload(
    session: Session,
    revision: EntityGraphRevision | None,
) -> dict[str, Any] | None:
    if revision is None:
        return None
    membership_table_rows = session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id))).where(
            col(EntityGraphRevisionMembership.revision_id) == revision.id
        )
    ).one()
    merged_count = session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id)))
        .where(col(EntityGraphRevisionMembership.revision_id) == revision.id)
        .where(col(EntityGraphRevisionMembership.membership_status) == "merged")
    ).one()
    count_payload = revision_count_payload(
        session,
        revision,
        membership_table_rows=int(membership_table_rows or 0),
    )
    membership_mode = (revision.metadata_json or {}).get("membership_mode", "full_snapshot")
    return {
        "id": str(revision.id),
        "revision_number": revision.revision_number,
        "status": revision.status,
        "source_kind": revision.source_kind,
        "source_run_id": str(revision.source_run_id) if revision.source_run_id else None,
        "graph_signature": revision.graph_signature,
        "updated_at": revision.updated_at,
        "membership_mode": membership_mode,
        "membership_storage": (
            "compact_overrides" if membership_mode == "canonical_overrides" else "table_rows"
        ),
        **count_payload,
        "merged_membership_count": count_payload["effective_merged_members"],
        "direct_merged_membership_rows": int(merged_count or 0),
    }


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument(
        "--include-storage",
        action="store_true",
        help=(
            "Include ontology table storage footprint diagnostics. This is useful "
            "for bloat investigations but adds work on large databases."
        ),
    )
    parser.add_argument("--max-database-mib", type=float, default=None)
    parser.add_argument("--max-table-mib", action="append", default=[], metavar="TABLE=MIB")
    parser.add_argument(
        "--max-table-bytes-per-row",
        action="append",
        default=[],
        metavar="TABLE=BYTES",
    )
    parser.add_argument(
        "--max-table-index-to-heap-ratio",
        action="append",
        default=[],
        metavar="TABLE=RATIO",
    )
    parser.add_argument(
        "--max-table-estimated-dead-row-ratio",
        action="append",
        default=[],
        metavar="TABLE=RATIO",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when the probe gate fails.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of pretty text.")
    args = parser.parse_args(argv)
    args.max_table_mib = parse_budget_args(args.max_table_mib)
    args.max_table_bytes_per_row = parse_budget_args(args.max_table_bytes_per_row)
    args.max_table_index_to_heap_ratio = parse_budget_args(
        args.max_table_index_to_heap_ratio
    )
    args.max_table_estimated_dead_row_ratio = parse_ratio_budget_args(
        args.max_table_estimated_dead_row_ratio
    )
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    engine = create_ontology_cli_engine()
    storage_gate_config = OntologyE2EScaleGateConfig(
        max_database_mib=args.max_database_mib,
        max_table_mib=args.max_table_mib,
        max_table_bytes_per_row=args.max_table_bytes_per_row,
        max_table_index_to_heap_ratio=args.max_table_index_to_heap_ratio,
        max_table_estimated_dead_row_ratio=args.max_table_estimated_dead_row_ratio,
    )
    try:
        with Session(engine) as session:
            payload = collect_probe(
                session,
                project_id=args.project_id,
                include_storage=args.include_storage,
                storage_gate_config=storage_gate_config,
            )
    except OperationalError as exc:
        capacity_payload = connection_capacity_error_payload(exc)
        if capacity_payload is None:
            raise
        payload = capacity_payload
    if args.json:
        print(json.dumps(payload, default=_json_default, separators=(",", ":"), sort_keys=True))
    else:
        print(json.dumps(payload, indent=2, default=_json_default, sort_keys=True))
    return _exit_code(payload, strict=args.strict)


def _exit_code(payload: dict[str, Any], *, strict: bool) -> int:
    if payload.get("error") or payload.get("status") == "error":
        return 2
    if strict and payload.get("gate_status") == "fail":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
