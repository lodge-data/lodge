"""Model version registration from uploaded bundles, and version approval."""

from __future__ import annotations

import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.files.access import readable_file_or_404
from backend.api.managed_pipelines.helpers import (
    _filter_definition_audience,
    _to_http_error,
)
from backend.api.modeling.bundle_job_routes import router as bundle_job_router
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404, _raise_admission
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.modeling.bundle_jobs import REGISTER_FILE
from backend.models.modeling.lifecycle import ModelVersionSource
from backend.models.pipelines import ManagedPipelineDefinition
from backend.modules.managed_pipelines.definitions.service import list_pipeline_definitions
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)
from backend.modules.modeling import ModelAdmissionError, approve_model_version
from backend.modules.modeling.bundle_jobs import (
    ModelBundleJobRead,
    bundle_job_read,
    enqueue_bundle_job,
    registration_request,
)
from backend.modules.modeling.contracts import (
    ModelPipelineStepRead,
    ModelVersionApproval,
    ModelVersionArtifactCreate,
    ModelVersionPipelineSwitch,
    ModelVersionRead,
)
from backend.modules.modeling.pipeline_steps import (
    PipelineModelStep,
    model_pipeline_steps,
    switch_pipeline_steps,
)

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.post(
    "/models/{model_id}/versions/from-file",
    response_model=ModelBundleJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def register_version_from_file(
    model_id: uuid.UUID,
    body: ModelVersionArtifactCreate,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> ModelBundleJobRead:
    """Queue registering an uploaded code bundle as a candidate version of a video events model.

    The caller must be able to train the model and read the file's bytes. The job copies the
    file's current bytes, so later changes to the project file cannot alter the version. Poll
    the returned job until it ends; on success it names the new version.
    """

    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.train")
        verify_project_irb_active(
            session,
            model.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            model.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        file_asset = readable_file_or_404(session, model.project_id, body.file_id, user)
        try:
            request = registration_request(model, file_asset)
        except ModelAdmissionError as exc:
            _raise_admission(exc)
            raise
        job = enqueue_bundle_job(
            session, model=model, operation=REGISTER_FILE, request=request, actor_id=actor_id
        )
        response.headers["Location"] = f"/api/models/{model.id}/bundle-jobs/{job.id}"
        return bundle_job_read(session, job)


@router.post(
    "/models/{model_id}/versions/{version_id}/approve",
    response_model=ModelVersionRead,
)
def approve_version(
    model_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ModelVersionApproval,
    user: AuthUser = Depends(get_current_user),
) -> ModelVersionRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.release")
        try:
            version = approve_model_version(
                session,
                model=model,
                version_id=version_id,
                evaluation_run_id=body.evaluation_run_id,
                note=body.note,
                actor_id=actor_id,
            )
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        if version.source_kind == ModelVersionSource.UPLOADED_ARTIFACT.value:
            # Commits the approval and its audit row together, or neither.
            record_event(
                session=session,
                event_type="model.version.approved",
                actor=user,
                target_type="model_version",
                target_id=str(version.id),
                details={
                    "model_id": str(model.id),
                    "project_id": str(model.project_id),
                    "version": version.version,
                    "source_kind": version.source_kind,
                    "artifact_sha256": version.artifact_sha256,
                    "approval_note": version.approval_note,
                    "evaluation_run_id": (
                        str(version.approval_evaluation_run_id)
                        if version.approval_evaluation_run_id
                        else None
                    ),
                },
                required=True,
            )
        else:
            session.commit()
        session.refresh(version)
        return ModelVersionRead.model_validate(version)


def _step_reads(steps: list[PipelineModelStep]) -> list[ModelPipelineStepRead]:
    return [ModelPipelineStepRead(**asdict(step)) for step in steps]


@router.get("/models/{model_id}/pipeline-steps", response_model=list[ModelPipelineStepRead])
def list_pipeline_steps(
    model_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> list[ModelPipelineStepRead]:
    """The pipeline Predict steps that run a version of this model, in pipelines the caller sees."""

    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        project = verify_project_access(session, model.project_id, user, capability="pipeline.read")
        definitions = _filter_definition_audience(
            session, project, list_pipeline_definitions(session, project=project), user
        )
        return _step_reads(model_pipeline_steps(session, model=model, definitions=definitions))


def _visible_definitions(
    session, project, user: AuthUser, wanted: list[uuid.UUID]
) -> list[ManagedPipelineDefinition]:
    """The named live pipelines of ``project`` the caller may see; any other id is a 404."""

    visible = {
        definition.id: definition
        for definition in _filter_definition_audience(
            session, project, list_pipeline_definitions(session, project=project), user
        )
    }
    if any(definition_id not in visible for definition_id in wanted):
        raise HTTPException(status_code=404, detail="pipeline definition not found")
    return [visible[definition_id] for definition_id in wanted]


@router.post(
    "/models/{model_id}/versions/{version_id}/pipelines",
    response_model=list[ModelPipelineStepRead],
)
def switch_version_pipelines(
    model_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ModelVersionPipelineSwitch,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> list[ModelPipelineStepRead]:
    """Make the named pipelines' Predict steps for this model run this approved version.

    Needs the release capability on the model, because it changes what the pipelines run, and
    the pipeline management capability. Each pipeline gets a new definition version; its
    triggers are kept as they are.
    """

    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.release")
        project = verify_project_access(session, model.project_id, user, capability="pipeline.read")
        definitions = _visible_definitions(session, project, user, body.definition_ids)
        try:
            steps = switch_pipeline_steps(
                session,
                project=project,
                model=model,
                version_id=version_id,
                definitions=definitions,
                actor_id=actor_id,
            )
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            session.rollback()
            raise _to_http_error(exc) from exc
        record_event(
            session=session,
            event_type="model.version.pipelines_switched",
            actor=user,
            target_type="model_version",
            target_id=str(version_id),
            details={
                "model_id": str(model.id),
                "project_id": str(model.project_id),
                "definition_ids": [str(definition.id) for definition in definitions],
            },
            required=True,
        )
        return _step_reads(steps)


router.include_router(bundle_job_router)
