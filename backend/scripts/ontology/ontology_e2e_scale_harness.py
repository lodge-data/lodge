"""Run a committed ontology projection/resolution/network stress workflow."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.harness import (
    OntologyE2EScaleHarnessConfig,
    run_ontology_e2e_scale_harness,
)
from backend.modules.ontology.e2e_scale.rollback_maintenance import (
    run_post_rollback_storage_maintenance,
)
from backend.modules.ontology.stress_fixture import OntologyStressFixtureConfig
from backend.modules.ontology.stress_fixture.probabilistic import (
    probabilistic_expected_active_count,
)
from backend.scripts.ontology.ontology_cli_db import (
    connection_capacity_error_payload,
    create_ontology_cli_engine,
)
from backend.scripts.ontology.ontology_e2e_scale_harness_args import (  # noqa: F401
    _non_negative_int_arg,
    _parse_args,
    _parse_budget_args,
    _parse_ratio_budget_args,
    _ratio_floor_arg,
)

_POSTGRES_SCALE_RUN_RESERVE_MIB = 8192
_MAX_HARNESS_PROJECT_NAME_LENGTH = 512


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.rollback and args.semantic_fact_lift_rows > 0:
        raise SystemExit(
            "--rollback cannot be used with --semantic-fact-lift-rows because "
            "DataTable ingest commits internally; use a disposable project or database."
        )
    if args.rollback and args.asset_boundary_person_groups > 0:
        raise SystemExit(
            "--rollback cannot be used with --asset-boundary-person-groups because "
            "DataTable ingest commits internally; use a disposable project or database."
        )
    disk_preflight = _disk_preflight(_effective_min_free_disk_mib(args))
    if disk_preflight["status"] == "fail":
        print(json.dumps({"gate_status": "fail", "gate_failures": [disk_preflight["message"]]}))
        return 2
    batch_tag = args.batch_tag or f"e2e-scale-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
    engine = create_ontology_cli_engine()
    try:
        with Session(engine) as session:
            project_id, created_project = _project_id_for_run(
                session, args=args, batch_tag=batch_tag
            )
            session.execute(
                text(f"SET statement_timeout = {max(0, int(args.statement_timeout_ms))}")
            )
            payload = run_ontology_e2e_scale_harness(
                session,
                config=OntologyE2EScaleHarnessConfig(
                    stress_fixture=OntologyStressFixtureConfig(
                        project_id=project_id,
                        batch_tag=batch_tag,
                        author_groups=args.author_groups,
                        author_duplicates=args.author_duplicates,
                        publication_groups=args.publication_groups,
                        publication_duplicates=args.publication_duplicates,
                        institution_groups=args.institution_groups,
                        institution_duplicates=args.institution_duplicates,
                        relationships=args.relationships,
                        derived_mentions=args.derived_mentions,
                        same_name_author_groups=args.same_name_author_groups,
                        pseudonym_author_groups=args.pseudonym_author_groups,
                        publication_conflict_groups=args.publication_conflict_groups,
                        semantic_fact_lift_rows=args.semantic_fact_lift_rows,
                        document_hard_id_groups=args.document_hard_id_groups,
                        document_ambiguous_groups=args.document_ambiguous_groups,
                        document_duplicates=args.document_duplicates,
                        document_mentions_per_doc=args.document_mentions_per_doc,
                        document_relationships=args.document_relationships,
                        probabilistic_groups=args.probabilistic_groups,
                        probabilistic_duplicates=args.probabilistic_duplicates,
                        probabilistic_review_groups=args.probabilistic_review_groups,
                        probabilistic_pseudonym_groups=args.probabilistic_pseudonym_groups,
                        asset_boundary_person_groups=args.asset_boundary_person_groups,
                        asset_boundary_person_duplicates=args.asset_boundary_person_duplicates,
                        asset_boundary_pseudonym_groups=args.asset_boundary_pseudonym_groups,
                    ),
                    sample_size=max(0, args.sample_size),
                    audit_limit=max(1, args.audit_limit),
                    max_database_mib=args.max_database_mib,
                    max_table_mib=_parse_budget_args(args.max_table_mib),
                    max_table_bytes_per_row=_parse_budget_args(args.max_table_bytes_per_row),
                    max_table_index_to_heap_ratio=_parse_budget_args(
                        args.max_table_index_to_heap_ratio
                    ),
                    max_table_estimated_dead_row_ratio=_parse_ratio_budget_args(
                        args.max_table_estimated_dead_row_ratio
                    ),
                    max_stage_seconds=_parse_budget_args(args.max_stage_seconds),
                    max_fixture_sql_stage_seconds=_parse_budget_args(
                        args.max_fixture_sql_stage_seconds
                    ),
                    max_audit_stage_seconds=_parse_budget_args(args.max_audit_stage_seconds),
                    max_resolution_stage_seconds=_parse_budget_args(
                        args.max_resolution_stage_seconds
                    ),
                    max_projection_stage_seconds=_parse_budget_args(
                        args.max_projection_stage_seconds
                    ),
                    max_semantic_materialization_stage_seconds=_parse_budget_args(
                        args.max_semantic_materialization_stage_seconds
                    ),
                    min_semantic_edge_materialization_ratio=(
                        args.min_semantic_edge_materialization_ratio
                    ),
                    min_semantic_evidence_coverage_ratio=(
                        args.min_semantic_evidence_coverage_ratio
                    ),
                    document_claim_gap_severity=args.document_claim_gap_severity,
                    commit_before_audit=not args.rollback,
                    enforce_storage_health=not args.rollback,
                    audit_storage_maintenance_min_rows=args.audit_storage_maintenance_min_rows,
                    vacuum_before_storage_footprint=args.vacuum_before_storage_footprint,
                    progress_callback=_progress_jsonl_callback(batch_tag)
                    if args.progress_jsonl
                    else None,
                ),
            )
            if created_project is not None:
                payload["created_project"] = created_project
            payload["disk_preflight"] = disk_preflight
            should_commit = not args.rollback and (
                payload.get("gate_status") == "pass" or args.keep_failed
            )
            payload["committed"] = should_commit
            if should_commit:
                session.commit()
            else:
                session.rollback()
                if args.rollback and not args.skip_rollback_storage_maintenance:
                    payload["post_rollback_storage_maintenance"] = (
                        run_post_rollback_storage_maintenance(session)
                    )
    except OperationalError as exc:
        capacity_payload = connection_capacity_error_payload(exc)
        if capacity_payload is None:
            raise
        payload = {
            "gate_status": "fail",
            "gate_failures": [capacity_payload["message"]],
            **capacity_payload,
        }
    print(json.dumps(payload, default=_json_default, indent=None if args.json else 2))
    return 0 if payload.get("gate_status") == "pass" else 2


def _project_id_for_run(
    session: Session,
    *,
    args: argparse.Namespace,
    batch_tag: str,
) -> tuple[uuid.UUID, dict[str, Any] | None]:
    if args.project_id is not None:
        return args.project_id, None
    owner = User(
        email=f"ontology-scale-{uuid.uuid4().hex}@example.invalid",
        display_name="Ontology Scale Harness",
        is_active=True,
        is_admin=True,
        force_password_change=False,
    )
    session.add(owner)
    session.flush()
    project_name = f"Ontology scale harness {batch_tag}"[:_MAX_HARNESS_PROJECT_NAME_LENGTH]
    project = Project(
        name=project_name,
        owner_id=owner.id,
        tenant_id=owner.tenant_id,
    )
    session.add(project)
    session.flush()
    return project.id, {
        "project_id": str(project.id),
        "owner_id": str(owner.id),
        "project_name": project.name,
    }


def _progress_jsonl_callback(batch_tag: str) -> Any:
    def emit(event: dict[str, Any]) -> None:
        print(
            json.dumps(
                {
                    "event": "ontology_e2e_scale_progress",
                    "batch_tag": batch_tag,
                    "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
                    **event,
                },
                default=_json_default,
                separators=(",", ":"),
            ),
            file=sys.stderr,
            flush=True,
        )

    return emit


def _disk_preflight(min_free_disk_mib: float | None) -> dict[str, Any]:
    usage = shutil.disk_usage("/")
    free_mib = round(usage.free / 1_048_576, 3)
    payload: dict[str, Any] = {
        "path": "/",
        "free_mib": free_mib,
        "min_free_mib": min_free_disk_mib,
        "status": "pass",
    }
    if min_free_disk_mib is not None and free_mib < min_free_disk_mib:
        payload["status"] = "fail"
        payload["message"] = (
            f"free disk {free_mib:.3f} MiB is below required {min_free_disk_mib:.3f} MiB"
        )
    return payload


def _effective_min_free_disk_mib(args: argparse.Namespace) -> float:
    if args.min_free_disk_mib is not None:
        return args.min_free_disk_mib
    return _estimated_scale_disk_mib(args)


def _estimated_scale_disk_mib(args: argparse.Namespace) -> float:
    raw_entities = (
        args.author_groups * args.author_duplicates
        + args.publication_groups * args.publication_duplicates
        + args.institution_groups * args.institution_duplicates
        + args.derived_mentions
    )
    canonical_entities = (
        args.author_groups
        + args.publication_groups
        + args.publication_conflict_groups
        + args.institution_groups
        + args.derived_mentions
    )
    relationship_assertions = args.relationships + args.derived_mentions
    projected_edges = args.relationships * 3
    document_hard_id_groups = getattr(args, "document_hard_id_groups", 0)
    document_ambiguous_groups = getattr(args, "document_ambiguous_groups", 0)
    document_duplicates = getattr(args, "document_duplicates", 1)
    document_mentions_per_doc = getattr(args, "document_mentions_per_doc", 1)
    document_relationships = getattr(args, "document_relationships", 0)
    document_groups = document_hard_id_groups + document_ambiguous_groups
    document_entity_mentions = document_groups * document_duplicates * document_mentions_per_doc
    document_canonical_entities = document_hard_id_groups
    document_canonical_entities += document_ambiguous_groups * document_duplicates
    if document_entity_mentions or document_relationships:
        raw_entities += document_entity_mentions
        canonical_entities += document_canonical_entities
        relationship_assertions += document_relationships
        projected_edges += document_relationships
    if args.semantic_fact_lift_rows:
        raw_entities += args.semantic_fact_lift_rows
        canonical_entities += args.semantic_fact_lift_rows
        relationship_assertions += args.semantic_fact_lift_rows
        projected_edges += args.semantic_fact_lift_rows
    probabilistic_groups = getattr(args, "probabilistic_groups", 0)
    probabilistic_duplicates = getattr(args, "probabilistic_duplicates", 0)
    if probabilistic_groups:
        raw_entities += probabilistic_groups * probabilistic_duplicates
        canonical_entities += probabilistic_expected_active_count(args)
    asset_boundary_groups = getattr(args, "asset_boundary_person_groups", 0)
    asset_boundary_duplicates = getattr(args, "asset_boundary_person_duplicates", 1)
    if asset_boundary_groups:
        raw_entities += asset_boundary_groups * asset_boundary_duplicates
        canonical_entities += asset_boundary_groups
    estimated_mib = (
        _POSTGRES_SCALE_RUN_RESERVE_MIB
        + raw_entities * 6 / 1024
        + canonical_entities * 3 / 1024
        + relationship_assertions * 3 / 1024
        + projected_edges * 4 / 1024
        + (document_groups * document_duplicates + document_relationships) * 4 / 1024
    )
    return float(math.ceil(estimated_mib))


def _json_default(value: Any) -> str | None:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
