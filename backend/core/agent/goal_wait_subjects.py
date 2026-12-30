"""Batch-read the persisted state of work awaited by durable agent goals."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.goal_wait_kinds import (
    WAIT_KIND_BRANCH_RUN,
    WAIT_KIND_CONNECTOR_IMPORT,
    WAIT_KIND_EMBEDDING_REFRESH,
    WAIT_KIND_ENTITY_RESOLUTION_RUN,
    WAIT_KIND_INPUT_REQUEST,
    WAIT_KIND_MANAGED_PIPELINE_RUN,
    WAIT_KIND_MAPPING_PURGE,
    WAIT_KIND_OPERATION_RUN,
    WAIT_KIND_TABULAR_MATERIALIZATION,
    SubjectState,
    WaitScope,
)
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.entity_embedding_reconcile import (
    EMBEDDING_RECONCILE_TERMINAL_STATUSES,
    EntityEmbeddingReconcileRun,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.knowledge.ontology_operations import (
    OPERATION_RUN_STATUSES,
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationRun,
)
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.project_branches import BRANCH_RUN_STATUSES, ProjectBranchMergeRun
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import (
    MAPPING_PURGE_STATUSES,
    TabularOntologyMappingPurgeRun,
)
from backend.modules.app_workspaces.compiler import JOB_TYPE as APP_BUILD_JOB_TYPE
from backend.modules.ontology.operations.run_scope import load_operation_run

# A governed action is worth sleeping on only while a reviewer or a worker holds
# it. Every other status is the agent's move, including ``approved``: a reviewer
# can approve without running, and nothing else would execute the run.
_OPERATION_RUN_HELD = {*REVIEW_PENDING_RUN_STATUSES, "executing"}

_SOURCES: dict[str, tuple[Any, set[str], str]] = {
    WAIT_KIND_INPUT_REQUEST: (AgentInputRequest, {"answered", "dismissed"}, "decision card"),
    WAIT_KIND_ENTITY_RESOLUTION_RUN: (
        EntityResolutionRun,
        {"completed", "failed", "cancelled"},
        "entity resolution run",
    ),
    WAIT_KIND_CONNECTOR_IMPORT: (IngestionJob, {"complete", "failed", "cancelled"}, "import"),
    WAIT_KIND_MANAGED_PIPELINE_RUN: (
        ManagedPipelineRun,
        {"succeeded", "failed", "cancelled", "skipped", "blocked", "awaiting_approval"},
        "pipeline run",
    ),
    WAIT_KIND_TABULAR_MATERIALIZATION: (
        TabularOntologyMaterializationRun,
        set(MATERIALIZATION_RUN_STATUSES.terminal),
        "mapping run",
    ),
    WAIT_KIND_OPERATION_RUN: (
        OntologyOperationRun,
        set(OPERATION_RUN_STATUSES) - _OPERATION_RUN_HELD,
        "governed action",
    ),
    WAIT_KIND_BRANCH_RUN: (
        ProjectBranchMergeRun,
        set(BRANCH_RUN_STATUSES.terminal),
        "branch run",
    ),
    WAIT_KIND_EMBEDDING_REFRESH: (
        EntityEmbeddingReconcileRun,
        set(EMBEDDING_RECONCILE_TERMINAL_STATUSES),
        "search index refresh",
    ),
    WAIT_KIND_MAPPING_PURGE: (
        TabularOntologyMappingPurgeRun,
        set(MAPPING_PURGE_STATUSES.terminal),
        "mapping cleanup",
    ),
}


def _state(kind: str, row: Any) -> SubjectState:
    _model, finished, label = _SOURCES[kind]
    status = row.status
    description = f"{label} {row.id} is {status}"
    if kind == WAIT_KIND_INPUT_REQUEST and status == "answered":
        description += f"; answer: {json.dumps(row.answer, ensure_ascii=False)}"
    if kind == WAIT_KIND_OPERATION_RUN and status in {"draft", "approved"}:
        return SubjectState(
            exists=True,
            status=status,
            terminal=True,
            description=f"{description} and has not run",
            next_step=(
                "it has no result yet. Move it on with control_ontology_operation if you are "
                "allowed to, otherwise tell the person it still has to be run"
            ),
        )
    return SubjectState(
        exists=True,
        status=status,
        terminal=status in finished,
        description=description,
        awaits_person=(
            kind == WAIT_KIND_INPUT_REQUEST
            or (kind == WAIT_KIND_OPERATION_RUN and status in REVIEW_PENDING_RUN_STATUSES)
        ),
    )


def probe_subject(
    session: Session, kind: str, subject_id: uuid.UUID, scope: WaitScope
) -> SubjectState:
    model, _finished, label = _SOURCES[kind]
    row: Any
    if kind == WAIT_KIND_OPERATION_RUN:
        # Found across branches, as the sweep reads it: a goal on Main may wait
        # on a proposal filed in a branch.
        row = load_operation_run(session, subject_id, project_id=scope.project_id)
    else:
        row = session.get(model, subject_id)
    if (
        row is None
        or row.project_id != scope.project_id
        or row.tenant_id != scope.tenant_id
        or (kind == WAIT_KIND_CONNECTOR_IMPORT and row.job_type == APP_BUILD_JOB_TYPE)
    ):
        return SubjectState(False, "unknown", False, f"no {label} with that id is visible here")
    return _state(kind, row)


def tracks_subject_kind(kind: str) -> bool:
    return kind in _SOURCES


def load_subject_states(
    session: Session,
    requested: dict[str, set[tuple[uuid.UUID, uuid.UUID]]],
    scopes: dict[uuid.UUID, WaitScope],
) -> dict[tuple[str, uuid.UUID, uuid.UUID], SubjectState]:
    """Read at most one query per kind, and never return another tenant's state."""
    states = {}
    for kind, pairs in requested.items():
        source = _SOURCES.get(kind)
        if source is None or not pairs:
            continue
        model, _finished, _label = source
        ids = {subject_id for _project_id, subject_id in pairs}
        projects = {project_id for project_id, _subject_id in pairs}
        columns = [model.id, model.project_id, model.tenant_id, model.status]
        if kind == WAIT_KIND_INPUT_REQUEST:
            columns.append(model.answer)
        query = select(*columns).where(col(model.id).in_(ids), col(model.project_id).in_(projects))
        if kind == WAIT_KIND_CONNECTOR_IMPORT:
            query = query.where(col(IngestionJob.job_type) != APP_BUILD_JOB_TYPE)
        rows = session.execute(query.execution_options(include_all_project_branches=True)).all()
        for row in rows:
            scope = scopes.get(row.project_id)
            if (row.project_id, row.id) in pairs and scope and row.tenant_id == scope.tenant_id:
                states[(kind, row.project_id, row.id)] = _state(kind, row)
    return states


def work_started_since(
    session: Session,
    *,
    scope: WaitScope,
    ids: set[uuid.UUID],
    since: datetime,
    conversation_id: uuid.UUID,
) -> list[tuple[str, uuid.UUID, SubjectState]]:
    """Work created since ``since`` that is still running.

    ``ids`` are the ids a turn's own changes returned, so another person's run
    in the same project is never mistaken for the chat's. A decision card names
    its conversation and needs no id.
    """
    running: list[tuple[str, uuid.UUID, SubjectState]] = []
    for kind, (model, finished, _label) in _SOURCES.items():
        if kind == WAIT_KIND_INPUT_REQUEST:
            mine = col(model.conversation_id) == conversation_id
        elif ids:
            mine = col(model.id).in_(ids)
        else:
            continue
        query = (
            select(model)
            .where(mine)
            .where(
                col(model.project_id) == scope.project_id, col(model.tenant_id) == scope.tenant_id
            )
            .where(col(model.status).not_in(sorted(finished)), col(model.created_at) >= since)
            .order_by(col(model.created_at), col(model.id))
        )
        if kind == WAIT_KIND_CONNECTOR_IMPORT:
            query = query.where(col(IngestionJob.job_type) != APP_BUILD_JOB_TYPE)
        rows = session.scalars(query.execution_options(include_all_project_branches=True))
        running.extend((kind, row.id, _state(kind, row)) for row in rows)
    return running
