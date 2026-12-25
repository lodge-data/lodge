"""Canonical projection envelope for ontology writes."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind

REVIEW_STATUS_ACCEPTED = "accepted"
REVIEW_STATUS_PROPOSED = "proposed"
REVIEW_STATUS_REJECTED = "rejected"
REVIEW_STATUS_SUPERSEDED = "superseded"
REVIEW_STATUS_MANUAL_ASSERTED = "manual_asserted"
REVIEW_STATUSES: frozenset[str] = frozenset(
    {
        REVIEW_STATUS_ACCEPTED,
        REVIEW_STATUS_PROPOSED,
        REVIEW_STATUS_REJECTED,
        REVIEW_STATUS_SUPERSEDED,
        REVIEW_STATUS_MANUAL_ASSERTED,
    }
)

PROJECTION_RUN_STATUS_RUNNING = "running"
PROJECTION_RUN_STATUS_COMPLETED = "completed"
PROJECTION_RUN_STATUS_BLOCKED = "blocked"
PROJECTION_RUN_STATUS_FAILED = "failed"


class ProjectionContractError(ValueError):
    """Raised when a projection write lacks required provenance."""


class ProjectionEnvelopeRequiredError(ProjectionContractError):
    """Raised when a graph write is attempted without an envelope."""


@dataclass(frozen=True)
class AssetSelection:
    """The source asset slice selected for one ontology projection."""

    asset_kind: AssetKind
    asset_id: uuid.UUID
    locator: dict[str, Any] | None = None
    materialization_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.asset_kind, AssetKind):
            object.__setattr__(self, "asset_kind", AssetKind(str(self.asset_kind)))
        if not isinstance(self.asset_id, uuid.UUID):
            object.__setattr__(self, "asset_id", uuid.UUID(str(self.asset_id)))
        if self.materialization_id is not None and not isinstance(
            self.materialization_id, uuid.UUID
        ):
            object.__setattr__(
                self,
                "materialization_id",
                uuid.UUID(str(self.materialization_id)),
            )
        locator = validate_asset_locator(
            self.asset_kind,
            self.locator,
            role="projection source locator",
        )
        object.__setattr__(self, "locator", locator)


@dataclass(frozen=True)
class ProjectionEnvelope:
    """Server-owned context attached to every ontology graph mutation."""

    run_id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    source: AssetSelection
    projector_id: str
    write_scope: str
    project_branch_id: uuid.UUID | None = None
    actor_id: uuid.UUID | None = None
    confidence: float | None = None
    review_status: str = REVIEW_STATUS_ACCEPTED

    def __post_init__(self) -> None:
        if not isinstance(self.run_id, uuid.UUID):
            object.__setattr__(self, "run_id", uuid.UUID(str(self.run_id)))
        if not isinstance(self.project_id, uuid.UUID):
            object.__setattr__(self, "project_id", uuid.UUID(str(self.project_id)))
        if self.tenant_id is not None and not isinstance(self.tenant_id, uuid.UUID):
            object.__setattr__(self, "tenant_id", uuid.UUID(str(self.tenant_id)))
        if self.project_branch_id is not None and not isinstance(self.project_branch_id, uuid.UUID):
            object.__setattr__(
                self,
                "project_branch_id",
                uuid.UUID(str(self.project_branch_id)),
            )
        if self.actor_id is not None and not isinstance(self.actor_id, uuid.UUID):
            object.__setattr__(self, "actor_id", uuid.UUID(str(self.actor_id)))
        if not isinstance(self.source, AssetSelection):
            raise ProjectionContractError("projection envelope source must be an AssetSelection")
        projector_id = _nonempty(self.projector_id, "projector_id")
        write_scope = _nonempty(self.write_scope, "write_scope")
        object.__setattr__(self, "projector_id", projector_id)
        object.__setattr__(self, "write_scope", write_scope)
        if self.confidence is not None and not 0 <= float(self.confidence) <= 1:
            raise ProjectionContractError("projection confidence must be between 0 and 1")
        if self.review_status not in REVIEW_STATUSES:
            raise ProjectionContractError(
                f"unknown review status {self.review_status!r}; allowed: {sorted(REVIEW_STATUSES)}"
            )


def start_projection_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_asset_kind: AssetKind,
    source_asset_id: uuid.UUID,
    source_materialization_id: uuid.UUID | None = None,
    source_locator: Mapping[str, Any] | None = None,
    policy_id: str | None = None,
    trigger_kind: str = "manual",
    projector_id: str,
    write_scope: str,
    actor_id: uuid.UUID | None = None,
    metadata: Mapping[str, Any] | None = None,
    stage_statuses: Mapping[str, Any] | None = None,
    confidence: float | None = None,
    review_status: str = REVIEW_STATUS_ACCEPTED,
) -> tuple[OntologyProjectionRun, ProjectionEnvelope]:
    """Create an append-only projection run and return its write envelope."""

    source = AssetSelection(
        asset_kind=source_asset_kind,
        asset_id=source_asset_id,
        locator=dict(source_locator) if source_locator else None,
        materialization_id=source_materialization_id,
    )
    projector_id = _nonempty(projector_id, "projector_id")
    write_scope = _nonempty(write_scope, "write_scope")
    trigger_kind = _nonempty(trigger_kind, "trigger_kind")
    run = OntologyProjectionRun(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        source_asset_kind=source.asset_kind.value,
        source_asset_id=source.asset_id,
        source_materialization_id=source.materialization_id,
        source_locator=source.locator,
        policy_id=policy_id,
        trigger_kind=trigger_kind,
        projector_id=projector_id,
        write_scope=write_scope,
        actor_id=actor_id,
        status=PROJECTION_RUN_STATUS_RUNNING,
        stage_statuses=dict(stage_statuses or {}),
        metadata_json=dict(metadata or {}),
    )
    session.add(run)
    session.flush()
    return run, ProjectionEnvelope(
        run_id=run.id,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=run.project_branch_id,
        source=source,
        projector_id=projector_id,
        write_scope=write_scope,
        actor_id=actor_id,
        confidence=confidence,
        review_status=review_status,
    )


def envelope_from_run(
    run: OntologyProjectionRun,
    *,
    confidence: float | None = None,
    review_status: str = REVIEW_STATUS_ACCEPTED,
) -> ProjectionEnvelope:
    """Rehydrate a write envelope from a persisted projection run."""

    return ProjectionEnvelope(
        run_id=run.id,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        project_branch_id=run.project_branch_id,
        source=AssetSelection(
            asset_kind=AssetKind(run.source_asset_kind),
            asset_id=run.source_asset_id,
            locator=run.source_locator,
            materialization_id=run.source_materialization_id,
        ),
        projector_id=run.projector_id,
        write_scope=run.write_scope,
        actor_id=run.actor_id,
        confidence=confidence,
        review_status=review_status,
    )


def require_projection_envelope(
    envelope: ProjectionEnvelope | None,
) -> ProjectionEnvelope:
    """Return ``envelope`` or raise the boundary error for guarded writes."""

    if envelope is None:
        raise ProjectionEnvelopeRequiredError(
            "ontology graph writes must be routed through a ProjectionEnvelope"
        )
    selected_branch_id = current_project_branch_id()
    if envelope.project_branch_id != selected_branch_id:
        raise ProjectionContractError(
            "projection envelope branch scope does not match the selected project branch: "
            f"envelope={envelope.project_branch_id}, selected={selected_branch_id}"
        )
    return envelope


def projection_column_values(
    envelope: ProjectionEnvelope | None,
    *,
    output_locator: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return storage columns copied to graph/contribution/provenance rows."""

    envelope = require_projection_envelope(envelope)
    return {
        **_projection_base_column_values(envelope),
        "output_locator": validate_asset_locator(
            AssetKind.ENTITY,
            output_locator,
            role="projection output locator",
        ),
    }


def generated_entity_projection_column_values(
    envelope: ProjectionEnvelope | None,
    *,
    properties: Iterable[str] | None = None,
    relationship_id: uuid.UUID | str | None = None,
) -> dict[str, Any]:
    """Return projection columns for internally generated entity output locators."""

    envelope = require_projection_envelope(envelope)
    return {
        **_projection_base_column_values(envelope),
        "output_locator": _generated_entity_output_locator(
            properties=properties,
            relationship_id=relationship_id,
        ),
    }


def projection_audit_values(envelope: ProjectionEnvelope | None) -> dict[str, Any]:
    """Return compact projection columns for contribution/provenance rows."""

    envelope = require_projection_envelope(envelope)
    return {
        "projection_run_id": envelope.run_id,
        "projector_id": envelope.projector_id,
        "write_scope": envelope.write_scope,
        "review_status": envelope.review_status,
    }


def mark_projection_stage(
    session: Session,
    run: OntologyProjectionRun,
    *,
    stage: str,
    status: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    """Update one stage entry in a projection run's status map."""

    stage = _nonempty(stage, "stage")
    status = _nonempty(status, "status")
    statuses = dict(run.stage_statuses or {})
    entry: dict[str, Any] = {"status": status, "updated_at": utcnow().isoformat()}
    if details:
        entry["details"] = dict(details)
    statuses[stage] = entry
    run.stage_statuses = statuses
    session.add(run)


def complete_projection_run(
    session: Session,
    run: OntologyProjectionRun,
    *,
    status: str = PROJECTION_RUN_STATUS_COMPLETED,
    failure_summary: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> None:
    """Mark a projection run terminal and stamp its denormalized counts."""

    # Local import: stamping pulls in every output model, which the many
    # start-only callers of this module never need.
    from backend.modules.ontology.projection.stamping import stamp_projection_run_counts

    status = _nonempty(status, "status")
    run.status = status
    run.completed_at = utcnow()
    run.failure_summary = failure_summary
    if metadata:
        run.metadata_json = {**(run.metadata_json or {}), **dict(metadata)}
    stamp_projection_run_counts(session, run)
    session.add(run)


def _projection_base_column_values(envelope: ProjectionEnvelope) -> dict[str, Any]:
    return {
        "projection_run_id": envelope.run_id,
        "source_asset_kind": envelope.source.asset_kind.value,
        "source_asset_id": envelope.source.asset_id,
        "source_materialization_id": envelope.source.materialization_id,
        "source_locator": envelope.source.locator,
        "projector_id": envelope.projector_id,
        "write_scope": envelope.write_scope,
        "confidence": envelope.confidence,
        "review_status": envelope.review_status,
    }


def _generated_entity_output_locator(
    *,
    properties: Iterable[str] | None,
    relationship_id: uuid.UUID | str | None,
) -> dict[str, Any] | None:
    if properties is not None and relationship_id is not None:
        raise ProjectionContractError(
            "generated entity output locator must target properties or relationship_id"
        )
    if relationship_id is not None:
        try:
            normalized_relationship_id = str(uuid.UUID(str(relationship_id)))
        except (TypeError, ValueError) as exc:
            raise ProjectionContractError(
                "generated entity output locator relationship_id must be a UUID"
            ) from exc
        return {"relationship_id": normalized_relationship_id}
    if properties is None:
        return None
    property_names = list(properties)
    if len(property_names) > 100:
        raise ProjectionContractError(
            "generated entity output locator properties exceed maximum of 100"
        )
    for property_name in property_names:
        if (
            not isinstance(property_name, str)
            or not property_name
            or len(property_name) > 256
            or any(ord(ch) < 32 for ch in property_name)
        ):
            raise ProjectionContractError(
                "generated entity output locator properties must be valid property names"
            )
    return {"properties": property_names} if property_names else None


def _nonempty(value: str | None, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ProjectionContractError(f"{field_name} must be nonempty")
    return text


__all__ = [
    "AssetSelection",
    "PROJECTION_RUN_STATUS_BLOCKED",
    "PROJECTION_RUN_STATUS_COMPLETED",
    "PROJECTION_RUN_STATUS_FAILED",
    "PROJECTION_RUN_STATUS_RUNNING",
    "ProjectionContractError",
    "ProjectionEnvelope",
    "ProjectionEnvelopeRequiredError",
    "REVIEW_STATUS_ACCEPTED",
    "REVIEW_STATUS_MANUAL_ASSERTED",
    "REVIEW_STATUS_PROPOSED",
    "REVIEW_STATUS_REJECTED",
    "REVIEW_STATUS_SUPERSEDED",
    "REVIEW_STATUSES",
    "complete_projection_run",
    "envelope_from_run",
    "generated_entity_projection_column_values",
    "mark_projection_stage",
    "projection_audit_values",
    "projection_column_values",
    "require_projection_envelope",
    "start_projection_run",
]
