"""Committed end-to-end ontology scale harness."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.e2e_scale.asset_boundary import (
    asset_boundary_scope_validation as collect_asset_boundary_scope_validation,
)
from backend.modules.ontology.e2e_scale.audit_summary import (
    summarize_identity_accuracy_audit,
    summarize_path_audit,
)
from backend.modules.ontology.e2e_scale.fixture_scope import fixture_scope_validation
from backend.modules.ontology.e2e_scale.gates import OntologyE2EScaleGateConfig, gate_failures
from backend.modules.ontology.e2e_scale.maintenance import (
    DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS,
    should_run_audit_storage_maintenance,
)
from backend.modules.ontology.e2e_scale.network_validation import (
    projection_validation as collect_projection_validation,
)
from backend.modules.ontology.e2e_scale.progress import (
    ScaleProgressCallback,
    child_progress,
    emit_progress,
)
from backend.modules.ontology.e2e_scale.resolution_fidelity import (
    resolution_fidelity_validation as collect_resolution_fidelity_validation,
)
from backend.modules.ontology.e2e_scale.resolution_plan import run_resolution_plan
from backend.modules.ontology.e2e_scale.semantic_scope import (
    semantic_scope_validation as collect_semantic_scope_validation,
)
from backend.modules.ontology.e2e_scale.storage import (
    AUDIT_HOT_TABLES,
    analyze_storage_footprint_tables,
    storage_footprint,
    vacuum_analyze_storage_footprint_tables,
)
from backend.modules.ontology.e2e_scale.unstructured import (
    unstructured_scope_validation as collect_unstructured_scope_validation,
)
from backend.modules.ontology.identity_resolution.auditing.accuracy_audit import (
    collect_identity_resolution_accuracy_audit,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)
from backend.modules.ontology.read_model_entities import active_entity_counts_by_type
from backend.modules.ontology.stress_fixture import (
    DERIVED_MENTION,
    STRESS_ASSET_PERSON,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.modules.ontology.stress_fixture.asset_boundary import (
    asset_boundary_expected_active_count,
    asset_boundary_fixture_enabled,
)
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
    probabilistic_expected_active_count,
    probabilistic_fixture_enabled,
)
from backend.modules.ontology.stress_fixture.unstructured import (
    expected_document_institution_count,
)


def _projection_validation(
    session: Session,
    *,
    project: Project,
    projection: Any,
) -> dict[str, Any]:
    return collect_projection_validation(session, project=project, projection=projection)


@dataclass(frozen=True)
class OntologyE2EScaleHarnessConfig:
    stress_fixture: OntologyStressFixtureConfig
    resolution_entity_types: tuple[str, ...] = (
        STRESS_AUTHOR,
        STRESS_PUBLICATION,
        STRESS_INSTITUTION,
        STRESS_DOCUMENT_INSTITUTION,
    )
    sample_size: int = 5
    audit_limit: int = 25
    max_database_mib: float | None = None
    max_table_mib: dict[str, float] = field(default_factory=dict)
    max_table_bytes_per_row: dict[str, float] = field(default_factory=dict)
    max_table_index_to_heap_ratio: dict[str, float] = field(default_factory=dict)
    max_table_estimated_dead_row_ratio: dict[str, float] = field(default_factory=dict)
    max_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_fixture_sql_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_audit_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_resolution_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_projection_stage_seconds: dict[str, float] = field(default_factory=dict)
    max_semantic_materialization_stage_seconds: dict[str, float] = field(default_factory=dict)
    min_semantic_edge_materialization_ratio: float | None = None
    min_semantic_evidence_coverage_ratio: float | None = None
    document_claim_gap_severity: str = "info"
    commit_before_audit: bool = False
    enforce_storage_health: bool = True
    audit_storage_maintenance_min_rows: int | None = DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS
    vacuum_before_storage_footprint: bool = False
    progress_callback: ScaleProgressCallback | None = None


def run_ontology_e2e_scale_harness(
    session: Session,
    *,
    config: OntologyE2EScaleHarnessConfig,
) -> dict[str, Any]:
    """Run source projection, resolution, revision activation, network projection, and audit.

    The run reads and writes as the project's owner: access-checked counts and
    audits show nothing to a caller who is no one.
    """

    project = session.get(Project, config.stress_fixture.project_id)
    if project is None:
        raise ValueError("project not found")
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        return _run_as_owner(session, project, config=config)


def _run_as_owner(
    session: Session, project: Project, *, config: OntologyE2EScaleHarnessConfig
) -> dict[str, Any]:
    started = time.perf_counter()
    stage_timings: dict[str, float] = {}
    progress = config.progress_callback
    project_id = project.id
    tenant_id = project.tenant_id

    baseline_counts = _timed(
        stage_timings,
        "baseline_active_counts",
        lambda: _active_counts(session, project),
        progress_callback=progress,
    )
    fixture = _timed(
        stage_timings,
        "fixture",
        lambda: create_ontology_stress_fixture(
            session,
            config=config.stress_fixture,
            progress_callback=child_progress(progress, parent_stage="fixture"),
        ),
        progress_callback=progress,
    )
    resolution = _timed(
        stage_timings,
        "resolution",
        lambda: run_resolution_plan(
            session,
            project=project,
            entity_types=_resolution_entity_types(config),
            progress_callback=child_progress(progress, parent_stage="resolution"),
        ),
        progress_callback=progress,
    )
    session.refresh(project)
    projection = _timed(
        stage_timings,
        "network_projection_materialization",
        lambda: materialize_network_graph_projection(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
        progress_callback=progress,
    )
    projection_validation = _timed(
        stage_timings,
        "network_projection_validation",
        lambda: _projection_validation(session, project=project, projection=projection),
        progress_callback=progress,
    )
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    fixture_scope = _timed(
        stage_timings,
        "fixture_scope_validation",
        lambda: fixture_scope_validation(
            config=config.stress_fixture,
            fixture=fixture,
        ),
        progress_callback=progress,
    )
    resolution_fidelity = _timed(
        stage_timings,
        "resolution_fidelity_validation",
        lambda: collect_resolution_fidelity_validation(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            active_revision_id=active_revision_id,
            fixture=fixture,
        ),
        progress_callback=progress,
    )
    if config.commit_before_audit:
        _timed(
            stage_timings,
            "commit_before_audit",
            lambda: _commit_and_clear_session(session),
            progress_callback=progress,
        )
        if should_run_audit_storage_maintenance(
            min_rows=config.audit_storage_maintenance_min_rows,
            fixture=fixture,
        ):
            _timed(
                stage_timings,
                "audit_storage_maintenance",
                lambda: analyze_storage_footprint_tables(
                    session,
                    table_names=AUDIT_HOT_TABLES,
                ),
                progress_callback=progress,
            )
    else:
        _timed(
            stage_timings,
            "audit_planner_statistics",
            lambda: analyze_storage_footprint_tables(
                session,
                table_names=AUDIT_HOT_TABLES,
            ),
            progress_callback=progress,
        )
    audit = _timed(
        stage_timings,
        "e2e_path_audit",
        lambda: collect_ontology_e2e_path_audit(
            session,
            project_id=project_id,
            sample_size=config.sample_size,
            limit=config.audit_limit,
            read_only=False,
        ),
        progress_callback=progress,
    )
    identity_accuracy_audit = _timed(
        stage_timings,
        "identity_resolution_accuracy_audit",
        lambda: collect_identity_resolution_accuracy_audit(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            document_claim_gap_severity=config.document_claim_gap_severity,
            sample_size=config.sample_size,
        ),
        progress_callback=progress,
    )
    semantic_scope_validation = _timed(
        stage_timings,
        "semantic_scope_validation",
        lambda: collect_semantic_scope_validation(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            fixture=fixture,
        ),
        progress_callback=progress,
    )
    unstructured_scope_validation = _timed(
        stage_timings,
        "unstructured_scope_validation",
        lambda: collect_unstructured_scope_validation(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            sample_size=config.sample_size,
        ),
        progress_callback=progress,
    )
    asset_boundary_scope_validation = _timed(
        stage_timings,
        "asset_boundary_scope_validation",
        lambda: collect_asset_boundary_scope_validation(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            active_revision_id=active_entity_graph_revision_id(session, project_id=project_id),
            fixture=fixture,
            sample_limit=config.audit_limit,
        ),
        progress_callback=progress,
    )
    if config.vacuum_before_storage_footprint:
        if not config.commit_before_audit:
            raise ValueError("vacuum_before_storage_footprint requires commit_before_audit")
        _timed(
            stage_timings,
            "storage_maintenance",
            lambda: vacuum_analyze_storage_footprint_tables(session),
            progress_callback=progress,
        )
    storage = _timed(
        stage_timings,
        "storage_footprint",
        lambda: storage_footprint(session),
        progress_callback=progress,
    )
    active_counts = _timed(
        stage_timings,
        "active_counts",
        lambda: _active_counts_by_scope(session, project_id=project_id, tenant_id=tenant_id),
        progress_callback=progress,
    )
    expected_counts = _expected_active_counts(config.stress_fixture)
    failures = _timed(
        stage_timings,
        "gate_evaluation",
        lambda: gate_failures(
            audit=audit,
            resolution=resolution,
            baseline_counts=baseline_counts,
            active_counts=active_counts,
            expected_counts=expected_counts,
            projection_validation=projection_validation,
            fixture_scope_validation=fixture_scope,
            identity_accuracy_audit=identity_accuracy_audit,
            fixture=fixture,
            semantic_scope_validation=semantic_scope_validation,
            unstructured_scope_validation=unstructured_scope_validation,
            asset_boundary_scope_validation=asset_boundary_scope_validation,
            resolution_fidelity_validation=resolution_fidelity,
            stage_timings=stage_timings,
            storage=storage,
            config=_gate_config(config),
        ),
        progress_callback=progress,
    )
    return {
        "gate_status": "pass" if not failures else "fail",
        "gate_failures": failures,
        "duration_sec": round(time.perf_counter() - started, 3),
        "stage_timings_sec": stage_timings,
        "project": fixture["project"],
        "batch_tag": fixture["batch_tag"],
        "fixture": fixture,
        "resolution": resolution,
        "baseline_active_counts": baseline_counts,
        "active_counts": active_counts,
        "expected_active_counts": expected_counts,
        "projection": projection_validation,
        "fixture_scope_validation": fixture_scope,
        "semantic_scope_validation": semantic_scope_validation,
        "unstructured_scope_validation": unstructured_scope_validation,
        "asset_boundary_scope_validation": asset_boundary_scope_validation,
        "resolution_fidelity_validation": resolution_fidelity,
        "identity_resolution_accuracy_audit": summarize_identity_accuracy_audit(
            identity_accuracy_audit,
            limit=config.audit_limit,
        ),
        "storage": storage,
        "audit": summarize_path_audit(audit, limit=config.audit_limit),
    }


def _timed(
    stage_timings: dict[str, float],
    stage_name: str,
    operation: Any,
    *,
    progress_callback: ScaleProgressCallback | None = None,
) -> Any:
    started = time.perf_counter()
    emit_progress(progress_callback, stage=stage_name, status="started")
    try:
        return operation()
    finally:
        elapsed = round(time.perf_counter() - started, 3)
        stage_timings[stage_name] = elapsed
        emit_progress(
            progress_callback,
            stage=stage_name,
            status="completed",
            duration_sec=elapsed,
        )


def _commit_and_clear_session(session: Session) -> None:
    session.commit()
    session.expunge_all()


def _gate_config(config: OntologyE2EScaleHarnessConfig) -> OntologyE2EScaleGateConfig:
    return OntologyE2EScaleGateConfig(
        max_database_mib=config.max_database_mib,
        max_table_mib=config.max_table_mib,
        max_table_bytes_per_row=config.max_table_bytes_per_row,
        max_table_index_to_heap_ratio=config.max_table_index_to_heap_ratio,
        max_table_estimated_dead_row_ratio=config.max_table_estimated_dead_row_ratio,
        max_stage_seconds=config.max_stage_seconds,
        max_fixture_sql_stage_seconds=config.max_fixture_sql_stage_seconds,
        max_audit_stage_seconds=config.max_audit_stage_seconds,
        max_resolution_stage_seconds=config.max_resolution_stage_seconds,
        max_projection_stage_seconds=config.max_projection_stage_seconds,
        max_semantic_materialization_stage_seconds=(
            config.max_semantic_materialization_stage_seconds
        ),
        min_semantic_edge_materialization_ratio=config.min_semantic_edge_materialization_ratio,
        min_semantic_evidence_coverage_ratio=config.min_semantic_evidence_coverage_ratio,
        enforce_storage_health=config.enforce_storage_health,
    )


def _active_counts(session: Session, project: Project) -> dict[str, int]:
    return _active_counts_by_scope(session, project_id=project.id, tenant_id=project.tenant_id)


def _active_counts_by_scope(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, int]:
    return active_entity_counts_by_type(session, project_id=project_id, tenant_id=tenant_id)


def _expected_active_counts(config: OntologyStressFixtureConfig) -> dict[str, int]:
    semantic_publication_conflict_overlap = min(
        config.semantic_fact_lift_rows,
        config.publication_groups,
        config.publication_conflict_groups,
    )
    counts = {
        STRESS_AUTHOR: config.author_groups,
        STRESS_PUBLICATION: (
            config.publication_groups
            + config.publication_conflict_groups
            + semantic_publication_conflict_overlap
        ),
        STRESS_INSTITUTION: config.institution_groups,
        STRESS_DOCUMENT_INSTITUTION: expected_document_institution_count(config),
        DERIVED_MENTION: config.derived_mentions,
        STRESS_AUTHORSHIP_FACT: config.semantic_fact_lift_rows,
    }
    if probabilistic_fixture_enabled(config):
        counts[STRESS_PROBABILISTIC_ORGANIZATION] = probabilistic_expected_active_count(config)
    if asset_boundary_fixture_enabled(config):
        counts[STRESS_ASSET_PERSON] = asset_boundary_expected_active_count(config)
    return counts


def _resolution_entity_types(config: OntologyE2EScaleHarnessConfig) -> tuple[str, ...]:
    entity_types = list(config.resolution_entity_types)
    if probabilistic_fixture_enabled(config.stress_fixture):
        entity_types.append(STRESS_PROBABILISTIC_ORGANIZATION)
    if asset_boundary_fixture_enabled(config.stress_fixture):
        entity_types.append(STRESS_ASSET_PERSON)
    return tuple(entity_types)


__all__ = [
    "OntologyE2EScaleHarnessConfig",
    "_projection_validation",
    "run_ontology_e2e_scale_harness",
]
