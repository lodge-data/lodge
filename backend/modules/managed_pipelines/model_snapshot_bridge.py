"""Retain model evidence before progress, results or errors enter pipeline state."""

from __future__ import annotations

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.modeling.lifecycle import ModelRun
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import run_actor
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineModelEvidenceLost,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    capture_snapshot,
    snapshot_digest,
)
from backend.modules.managed_pipelines.runtime.snapshot_capture import input_snapshot
from backend.modules.modeling.history_admission import is_unverifiable_history
from backend.modules.modeling.snapshot_access import require_run, require_version


def seal_model_subject(session: Session, node, subject) -> None:
    project = session.get(Project, node.project_id)
    pipeline = session.get(ManagedPipelineRun, node.run_id)
    if project is None or pipeline is None:
        raise ManagedPipelineValidationError("The model's pipeline is unavailable")
    actor = run_actor(session, project, pipeline)
    kind, guard = (
        ("run", require_run) if isinstance(subject, ModelRun) else ("version", require_version)
    )
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor))):
        try:
            proof = guard(session, subject)
        except HTTPException as exc:
            refusal = (
                ManagedPipelineModelEvidenceLost
                if is_unverifiable_history(exc)
                else ManagedPipelineValidationError
            )
            raise refusal("The model's original inputs are unavailable") from exc
    asset = {
        "model_subject": {"kind": kind, "id": str(subject.id)},
        "read_tuples": sorted(proof["read_tuples"]),
        "export_tuples": sorted(proof["export_tuples"]),
    }
    previous = input_snapshot(session, project, node, actor)
    if previous is None:
        raise ManagedPipelineValidationError("The model step has no saved input evidence")
    if previous["snapshot"]["digest"] == snapshot_digest(asset):
        return
    capture_snapshot(
        session,
        project,
        node,
        asset,
        actor_id=actor,
        sources=[
            {
                "asset_kind": "model",
                "asset_id": str(subject.model_id),
                "model_subject": {"kind": kind, "id": str(subject.id)},
            }
        ],
        parents=[previous],
        purpose="input",
        table_read_tuples=proof["read_tuples"],
        table_export_tuples=proof["export_tuples"],
    )
