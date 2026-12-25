"""Read-only project-wide status for work that is not finished yet."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.identity_resolution import (
    ACTIVE_RESOLUTION_RUN_STATUSES,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch
from backend.models.knowledge.ontology_operations import (
    OPEN_RUN_STATUSES,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.modeling.lifecycle import ModelAsset, ModelRun
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.modules.app_workspaces.compiler import JOB_TYPE as APP_BUILD_JOB_TYPE

ACTIVE_WORK_STATUS_ORDER = {
    "pending": 0,
    "queued": 0,
    "provisioning": 1,
    "approved": 1,
    "running": 2,
    "executing": 2,
    "awaiting_approval": 3,
    "pending_approval": 3,
    "pending_output_review": 3,
    "cancelling": 4,
    "paused": 5,
}


@dataclass(frozen=True)
class ActiveWork:
    """Normalized active-work row shared by Home and workspace tabs."""

    id: str
    kind: str
    label: str
    status: str
    at: datetime
    workspace_kind: str | None = None
    workspace_id: uuid.UUID | None = None
    resource_id: uuid.UUID | None = None


def _label(value: str) -> str:
    words = value.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "Work"


def _utc(at: datetime) -> datetime:
    """Every row's timestamp as an aware UTC instant.

    The sort at the end of ``list_active_work`` orders one list built from
    eight tables, and seven of them store ``updated_at`` as ``timestamptz``
    while ``ontology_projection_runs`` stores it naive. Comparing the two
    raises, so a project that happened to have a projection run in flight
    beside any other active work answered 500 instead of listing its work --
    and a project that re-materializes on a schedule is in that state most of
    the time.

    Naive values are read as UTC because that is what the writers store; the
    column is the outlier, not the instant it holds. Normalizing HERE rather
    than at each of the eight call sites is deliberate: this is the one funnel
    every row passes through, so a ninth source cannot reintroduce the crash.
    """

    return at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at.astimezone(timezone.utc)


def _active(
    *,
    id: uuid.UUID,
    kind: str,
    label: str,
    status: str,
    at: datetime,
    workspace_kind: str | None = None,
    workspace_id: uuid.UUID | None = None,
    resource_id: uuid.UUID | None = None,
) -> ActiveWork:
    return ActiveWork(
        id=f"{kind}:{id}",
        kind=kind,
        label=label,
        status=status,
        at=_utc(at),
        workspace_kind=workspace_kind,
        workspace_id=workspace_id,
        resource_id=resource_id,
    )


def list_active_work(session: Session, project_id: uuid.UUID) -> list[ActiveWork]:
    """Return the complete active set for one authorized project.

    Each source is queried by its project/status index. The result is not
    truncated: Home bounds the visual region and keeps every row scrollable,
    while tab matching only needs the normalized set.
    """

    items: list[ActiveWork] = []

    managed_rows = session.execute(
        sa.select(
            col(ManagedPipelineRun.id),
            col(ManagedPipelineRun.status),
            col(ManagedPipelineRun.updated_at),
            col(ManagedPipelineDefinition.name),
            col(ManagedPipelineRun.definition_id),
        )
        .join(
            ManagedPipelineDefinition,
            col(ManagedPipelineDefinition.id) == col(ManagedPipelineRun.definition_id),
        )
        .where(col(ManagedPipelineRun.project_id) == project_id)
        .where(
            col(ManagedPipelineRun.status).in_(
                (
                    ManagedPipelineRunStatus.PENDING.value,
                    ManagedPipelineRunStatus.RUNNING.value,
                    ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
                )
            )
        )
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="managed_pipeline_run",
            label=row[3],
            status=row[1],
            at=row[2],
            workspace_kind="workflow_automation",
            workspace_id=row[4],
        )
        for row in managed_rows
    )

    model_rows = session.execute(
        sa.select(
            col(ModelRun.id),
            col(ModelRun.status),
            col(ModelRun.updated_at),
            col(ModelRun.model_id),
            col(ModelAsset.name),
        )
        .join(ModelAsset, col(ModelAsset.id) == col(ModelRun.model_id))
        .where(col(ModelRun.project_id) == project_id)
        .where(col(ModelRun.status).in_(("queued", "provisioning", "running", "cancelling")))
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="model_run",
            label=row[4],
            status=row[1],
            at=row[2],
            workspace_kind="model_studio",
            workspace_id=project_id,
            resource_id=row[3],
        )
        for row in model_rows
    )

    resolution_rows = session.execute(
        sa.select(
            col(EntityResolutionRun.id),
            col(EntityResolutionRun.status),
            col(EntityResolutionRun.updated_at),
            col(EntityResolutionRun.entity_type_name),
        )
        .where(col(EntityResolutionRun.project_id) == project_id)
        .where(col(EntityResolutionRun.status).in_(ACTIVE_RESOLUTION_RUN_STATUSES))
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="ontology_resolution",
            label=f"{row[3]} resolution",
            status=row[1],
            at=row[2],
            workspace_kind="ontology",
        )
        for row in resolution_rows
    )

    extraction_rows = session.execute(
        sa.select(
            col(OntologyExtractionBatch.id),
            col(OntologyExtractionBatch.status),
            col(OntologyExtractionBatch.updated_at),
        )
        .where(col(OntologyExtractionBatch.project_id) == project_id)
        .where(col(OntologyExtractionBatch.status).in_(("queued", "running", "paused")))
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="ontology_extraction",
            label="Ontology extraction",
            status=row[1],
            at=row[2],
            workspace_kind="ontology",
        )
        for row in extraction_rows
    )

    projection_rows = session.execute(
        sa.select(
            col(OntologyProjectionRun.id),
            col(OntologyProjectionRun.status),
            col(OntologyProjectionRun.updated_at),
        )
        .where(col(OntologyProjectionRun.project_id) == project_id)
        .where(col(OntologyProjectionRun.status) == "running")
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="ontology_projection",
            label="Ontology projection",
            status=row[1],
            at=row[2],
            workspace_kind="ontology",
        )
        for row in projection_rows
    )

    operation_rows = session.execute(
        sa.select(
            col(OntologyOperationRun.id),
            col(OntologyOperationRun.status),
            col(OntologyOperationRun.updated_at),
            col(OntologyOperationTypeDefinition.display_name),
        )
        .join(
            OntologyOperationTypeDefinition,
            col(OntologyOperationTypeDefinition.id) == col(OntologyOperationRun.operation_type_id),
        )
        .where(col(OntologyOperationRun.project_id) == project_id)
        # A draft is not in flight yet; every other open run is.
        .where(col(OntologyOperationRun.status).in_([s for s in OPEN_RUN_STATUSES if s != "draft"]))
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="ontology_operation",
            label=row[3],
            status=row[1],
            at=row[2],
            workspace_kind="ontology",
        )
        for row in operation_rows
    )

    legacy_pipeline_rows = session.execute(
        sa.select(
            col(PipelineRun.id),
            col(PipelineRun.pipeline_type),
            col(PipelineRun.status),
            col(PipelineRun.updated_at),
        )
        .where(col(PipelineRun.project_id) == project_id)
        .where(
            col(PipelineRun.status).not_in(
                ("complete", "completed", "succeeded", "failed", "cancelled", "skipped")
            )
        )
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="pipeline_run",
            label=_label(row[1]),
            status=row[2],
            at=row[3],
            resource_id=row[0],
        )
        for row in legacy_pipeline_rows
    )

    ingestion_rows = session.execute(
        sa.select(
            col(IngestionJob.id),
            col(IngestionJob.job_type),
            col(IngestionJob.status),
            col(IngestionJob.updated_at),
        )
        .where(col(IngestionJob.project_id) == project_id)
        .where(col(IngestionJob.job_type) != APP_BUILD_JOB_TYPE)
        .where(col(IngestionJob.status).in_(("pending", "running")))
    ).all()
    items.extend(
        _active(
            id=row[0],
            kind="ingestion_job",
            label=_label(row[1]),
            status=row[2],
            at=row[3],
            resource_id=row[0],
        )
        for row in ingestion_rows
    )

    items.sort(
        key=lambda item: (
            item.at,
            -ACTIVE_WORK_STATUS_ORDER.get(item.status, 6),
            item.id,
        ),
        reverse=True,
    )
    return items


__all__ = ["ActiveWork", "list_active_work"]
