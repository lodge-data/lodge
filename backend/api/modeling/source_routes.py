"""A video events model's editable source: read, edit files, start from a version, build."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.ide_routes import router as ide_router
from backend.api.modeling.routes import _model_or_404, _raise_admission
from backend.core.auth.base import AuthUser
from backend.models.modeling.bundle_jobs import BUILD_SOURCE, START_SOURCE
from backend.modules.modeling import ModelAdmissionError
from backend.modules.modeling.bundle_jobs import (
    ModelBundleJobRead,
    bundle_job_read,
    enqueue_bundle_job,
)
from backend.modules.modeling.history_admission import is_unverifiable_history
from backend.modules.modeling.source_contracts import (
    ModelSourceBuild,
    ModelSourceRead,
    ModelSourceStart,
    ModelSourceWrite,
)
from backend.modules.modeling.source_draft import delete_file, load_tree, write_file
from backend.modules.modeling.source_service import (
    draft_to_build,
    require_revision,
    source_read,
    start_base,
)

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.get("/models/{model_id}/source", response_model=ModelSourceRead)
def get_model_source(
    model_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ModelSourceRead:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        try:
            return source_read(load_tree(model))
        except ModelAdmissionError as exc:
            _raise_admission(exc)
            raise
        except HTTPException as exc:
            if not is_unverifiable_history(exc):
                raise
            # The draft's base version is withheld, so its files are too. Say
            # which revision to replace, so a new draft can start without it.
            raise HTTPException(
                409,
                {
                    "code": "model_source_base_unverifiable",
                    "message": (
                        "This draft started from a version whose original training inputs "
                        "changed after it was trained. Start a new draft from another "
                        "version or the reference model. Earlier revisions are kept."
                    ),
                    "revision": model.source_revision,
                },
            ) from None


@router.put("/models/{model_id}/source/files/{path:path}", response_model=ModelSourceRead)
def put_model_source_file(
    model_id: uuid.UUID,
    body: ModelSourceWrite,
    path: str = Path(min_length=1, max_length=512),
    user: AuthUser = Depends(get_current_user),
) -> ModelSourceRead:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.train")
        verify_project_irb_active(
            session, model.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, model.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        try:
            tree = write_file(
                session,
                model,
                path=path,
                content=body.content,
                expected_revision=body.expected_revision,
            )
            session.commit()
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
            raise
        return source_read(tree)


@router.delete("/models/{model_id}/source/files/{path:path}", response_model=ModelSourceRead)
def delete_model_source_file(
    model_id: uuid.UUID,
    path: str = Path(min_length=1, max_length=512),
    expected_revision: int = Query(ge=1),
    user: AuthUser = Depends(get_current_user),
) -> ModelSourceRead:
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.train")
        verify_project_irb_active(
            session, model.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, model.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        try:
            tree = delete_file(session, model, path=path, expected_revision=expected_revision)
            session.commit()
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
            raise
        return source_read(tree)


@router.post(
    "/models/{model_id}/source/start",
    response_model=ModelBundleJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_model_source(
    model_id: uuid.UUID,
    body: ModelSourceStart,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> ModelBundleJobRead:
    """Queue replacing the draft with a version's bundle files or the template.

    Reading a version's bundle can outlast a request, so this answers with a job to poll; on
    success it names the draft revision written.
    """

    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.train")
        verify_project_irb_active(
            session, model.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, model.project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        try:
            start_base(session, model, version_id=body.version_id)
            require_revision(model, body.expected_revision)
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
            raise
        job = enqueue_bundle_job(
            session,
            model=model,
            operation=START_SOURCE,
            request={
                "version_id": str(body.version_id) if body.version_id else None,
                "expected_revision": body.expected_revision,
            },
            actor_id=actor_id,
        )
        response.headers["Location"] = f"/api/models/{model.id}/bundle-jobs/{job.id}"
        return bundle_job_read(session, job)


@router.post(
    "/models/{model_id}/source/build",
    response_model=ModelBundleJobRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def build_model_source(
    model_id: uuid.UUID,
    body: ModelSourceBuild,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> ModelBundleJobRead:
    """Queue packing the source over its base bundle as the next candidate version.

    Answers with a job to poll; on success it names the new version.
    """

    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.train")
        verify_project_irb_active(
            session, model.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, model.project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        try:
            draft_to_build(session, model, expected_revision=body.expected_revision)
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
            raise
        job = enqueue_bundle_job(
            session,
            model=model,
            operation=BUILD_SOURCE,
            request={"expected_revision": body.expected_revision},
            actor_id=actor_id,
        )
        response.headers["Location"] = f"/api/models/{model.id}/bundle-jobs/{job.id}"
        return bundle_job_read(session, job)


router.include_router(ide_router)

__all__ = ["router"]
