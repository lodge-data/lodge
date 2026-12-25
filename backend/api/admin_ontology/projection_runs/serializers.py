"""Row -> read-model serializers for the list and detail projection-run views."""

from __future__ import annotations

from typing import Any

from backend.api.admin_ontology.projection_runs.common import elapsed_seconds, string_or_none
from backend.api.admin_ontology.projection_runs.contracts import (
    ProjectionRunCountsRead,
    ProjectionRunFunnelRead,
    ProjectionRunListItemRead,
    ProjectionRunObservabilityRead,
    ProjectionRunProjectorRead,
    ProjectionRunProofCheckRead,
    ProjectionRunProofRead,
    ProjectionRunSourceRead,
    ProjectionRunStageRead,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.ontology.projection.proof import evaluate_projection_run_proof
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.projection_registry import (
    OntologyProjectorDefinition,
    all_ontology_projectors,
)


def to_list_item(
    row: OntologyProjectionRun,
    *,
    counts: ProjectionRunCountsRead,
    source_label: str,
) -> ProjectionRunListItemRead:
    # The lean row deliberately never reads row.metadata_json (deferred), so
    # the projector read falls back to registry/key-derived labels only.
    return ProjectionRunListItemRead(
        id=row.id,
        project_id=row.project_id,
        source=ProjectionRunSourceRead(
            asset_kind=row.source_asset_kind,
            asset_id=row.source_asset_id,
            label=source_label,
            source_materialization_id=row.source_materialization_id,
            source_locator=row.source_locator,
        ),
        policy_id=row.policy_id,
        trigger_kind=row.trigger_kind,
        projector=projector_read(row.projector_id, {}),
        status=row.status,
        stages_compact=stages_compact(row.stage_statuses or {}),
        counts=counts,
        counts_stamped=row.status == "running" or row.entity_count is not None,
        funnel=funnel_read(row),
        failure_summary=row.failure_summary,
        started_at=row.started_at,
        completed_at=row.completed_at,
        duration_seconds=duration_seconds(row),
    )


def funnel_read(row: OntologyProjectionRun) -> ProjectionRunFunnelRead:
    return ProjectionRunFunnelRead(
        records_extracted=row.records_extracted,
        records_parsed=row.records_parsed,
        entities_bound=row.entities_bound,
        entities_unbound=row.entities_unbound,
        relations_parsed=row.relations_parsed,
        edges_created=row.edges_created,
    )


def stages_compact(raw_statuses: dict[str, Any]) -> dict[str, str]:
    """Stage -> status map in canonical stage order (extras sorted last)."""

    out: dict[str, str] = {}
    extras = sorted(set(raw_statuses) - set(DEFAULT_PROJECTION_STAGE_ORDER))
    for stage in (*DEFAULT_PROJECTION_STAGE_ORDER, *extras):
        raw = raw_statuses.get(stage)
        status_value = raw.get("status") if isinstance(raw, dict) else None
        out[stage] = str(status_value or "pending")
    return out


def to_read(
    row: OntologyProjectionRun,
    *,
    counts: ProjectionRunCountsRead,
    source_label: str,
    failure_samples: list[str],
) -> ProjectionRunObservabilityRead:
    projector = projector_read(row.projector_id, row.metadata_json or {})
    projector_registered = projector_definition(row.projector_id) is not None
    failure_summary = row.failure_summary
    if failure_summary and failure_summary not in failure_samples:
        failure_samples = [failure_summary, *failure_samples]
    return ProjectionRunObservabilityRead(
        id=row.id,
        project_id=row.project_id,
        source=ProjectionRunSourceRead(
            asset_kind=row.source_asset_kind,
            asset_id=row.source_asset_id,
            label=source_label,
            source_materialization_id=row.source_materialization_id,
            source_locator=row.source_locator,
        ),
        policy_id=row.policy_id,
        trigger_kind=row.trigger_kind,
        projector=projector,
        write_scope=row.write_scope,
        actor_id=row.actor_id,
        status=row.status,
        stages=stages(row.stage_statuses or {}, row.metadata_json or {}),
        counts=counts,
        proof=proof_read(row, counts=counts, projector_registered=projector_registered),
        failure_summary=failure_summary,
        failure_samples=failure_samples[:3],
        started_at=row.started_at,
        completed_at=row.completed_at,
        duration_seconds=duration_seconds(row),
        metadata_json=row.metadata_json or {},
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def proof_read(
    row: OntologyProjectionRun,
    *,
    counts: ProjectionRunCountsRead,
    projector_registered: bool,
) -> ProjectionRunProofRead:
    report = evaluate_projection_run_proof(
        row,
        projector_registered=projector_registered,
        counts={
            "canonical_entities": counts.canonical_entities,
            "canonical_relationships": counts.canonical_relationships,
            "entity_contributions": counts.entity_contributions,
            "relationship_contributions": counts.relationship_contributions,
            "property_provenance": counts.property_provenance,
            "entity_profiles": counts.entity_profiles,
            "proposals": counts.proposals,
        },
    )
    return ProjectionRunProofRead(
        status=report.status,
        covered_invariant_names=list(report.covered_invariant_names),
        failed_invariant_names=list(report.failed_invariant_names),
        missing_invariant_names=list(report.missing_invariant_names),
        checks=[
            ProjectionRunProofCheckRead(
                name=check.name,
                label=check.label,
                status=check.status,
                message=check.message,
            )
            for check in report.checks
        ],
    )


def projector_read(projector_id: str, metadata: dict[str, Any]) -> ProjectionRunProjectorRead:
    definition = projector_definition(projector_id)
    if definition is None:
        key = projector_id.split(":", 1)[0]
        return ProjectionRunProjectorRead(
            projector_id=projector_id,
            projector_key=key,
            label=key.replace("_", " "),
            target_asset_key=string_or_none(metadata.get("projection_target_asset_key")),
        )
    return ProjectionRunProjectorRead(
        projector_id=projector_id,
        projector_key=definition.key,
        label=definition.label,
        stage=definition.stage,
        target_asset_key=definition.target_asset_key,
        description=definition.description,
    )


def projector_definition(projector_id: str) -> OntologyProjectorDefinition | None:
    projectors = sorted(
        all_ontology_projectors(),
        key=lambda definition: len(definition.key),
        reverse=True,
    )
    for definition in projectors:
        if projector_id == definition.key or projector_id.startswith(f"{definition.key}:"):
            return definition
    return None


def stages(raw_statuses: dict[str, Any], metadata: dict[str, Any]) -> list[ProjectionRunStageRead]:
    order = stage_order(metadata)
    seen: set[str] = set()
    out: list[ProjectionRunStageRead] = []
    for stage in order:
        out.append(stage_read(stage, raw_statuses.get(stage)))
        seen.add(stage)
    for stage in sorted(set(raw_statuses) - seen):
        out.append(stage_read(stage, raw_statuses.get(stage)))
    return out


def stage_order(metadata: dict[str, Any]) -> tuple[str, ...]:
    raw = metadata.get("projection_stage_order")
    if not isinstance(raw, list):
        return DEFAULT_PROJECTION_STAGE_ORDER
    order = tuple(str(item) for item in raw if isinstance(item, str) and item)
    return order or DEFAULT_PROJECTION_STAGE_ORDER


def stage_read(stage: str, raw: Any) -> ProjectionRunStageRead:
    if isinstance(raw, dict):
        status_value = raw.get("status")
        details = raw.get("details")
        details_dict = details if isinstance(details, dict) else {}
        return ProjectionRunStageRead(
            stage=stage,
            status=str(status_value or "pending"),
            updated_at=string_or_none(raw.get("updated_at")),
            message=stage_message(details_dict),
            details=dict(details_dict),
        )
    return ProjectionRunStageRead(stage=stage, status="pending")


def stage_message(details: dict[str, Any]) -> str | None:
    reason = details.get("reason")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    error = details.get("error")
    if isinstance(error, str) and error.strip():
        return error.strip()
    return None


def duration_seconds(row: OntologyProjectionRun) -> float | None:
    if row.completed_at is None:
        return None
    return elapsed_seconds(row.started_at, row.completed_at)
