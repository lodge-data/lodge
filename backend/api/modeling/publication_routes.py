"""Global model weights, authorized project bindings, and consumer-local inference."""

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException

from backend.api.auth import get_current_user, require_system_admin
from backend.api.deps import get_session, verify_project_capability
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _selected_branch
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project
from backend.modules.modeling.publication_access import publication_command
from backend.modules.modeling.publication_bindings import bind_platform_model
from backend.modules.modeling.publication_catalog import publication_catalog
from backend.modules.modeling.publication_contracts import (
    PlatformModelBind,
    PlatformModelBindingRead,
    PlatformModelPublicationRead,
    PlatformModelPublicationReceipt,
    PlatformModelPublish,
)
from backend.modules.modeling.publications import publish_qualified_model, publish_standard_model

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.get(
    "/projects/{project_id}/model-publications", response_model=list[PlatformModelPublicationRead]
)
def list_platform_models(
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
    user: AuthUser = Depends(get_current_user),
) -> list[PlatformModelPublicationRead]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.read")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        _selected_branch(session, project=project, branch_id=branch_id)
        return publication_catalog(session, project_id=project_id, tenant_id=project.tenant_id)


@router.post(
    "/projects/{project_id}/model-publications/{publication_id}/bindings",
    response_model=PlatformModelBindingRead,
)
def bind_published_model(
    project_id: uuid.UUID,
    publication_id: uuid.UUID,
    body: PlatformModelBind,
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
    user: AuthUser = Depends(get_current_user),
) -> PlatformModelBindingRead:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "model.write")
        verify_project_capability(session, project_id, user, "model.release")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        _selected_branch(session, project=project, branch_id=branch_id)
        deployment = bind_platform_model(
            session,
            project_id=project_id,
            publication_id=publication_id,
            serving_profile_id=body.serving_profile_id,
            user=user,
            name=body.name,
            make_default_encoder=body.make_default_encoder,
        )
        result = PlatformModelBindingRead(
            publication_id=publication_id,
            model_id=deployment.model_id,
            model_version_id=deployment.model_version_id,
            deployment_id=deployment.id,
        )
        record_event(
            session=session,
            actor=user,
            event_type="model.publication.bound",
            target_type="model",
            target_id=str(deployment.model_id),
            details=result.model_dump(mode="json"),
            required=True,
        )
        session.commit()
        return result


@router.post("/admin/platform/model-publications", response_model=PlatformModelPublicationReceipt)
def publish_model(
    body: PlatformModelPublish,
    user: AuthUser = Depends(require_system_admin),
) -> PlatformModelPublicationReceipt:
    with get_session() as session:
        if body.deployment_id is not None:
            publication = publish_standard_model(
                session, deployment_id=body.deployment_id, actor=user
            )
        else:
            assert body.qualification_job_id is not None
            publication = publish_qualified_model(
                session, qualification_job_id=body.qualification_job_id, actor=user
            )
        record_event(
            session=session,
            actor=user,
            event_type="model.publication.published",
            target_type="model_publication",
            target_id=str(publication.id),
            details={
                "digest": publication.digest,
                "state": publication.state,
                "qualification_job_id": str(body.qualification_job_id)
                if body.qualification_job_id
                else None,
                "deployment_id": str(body.deployment_id) if body.deployment_id else None,
                "operator_approved": publication.certification.get("operator_approved", False),
                "precision_shortfall_accepted": publication.certification.get(
                    "precision_shortfall_accepted", False
                ),
                "m1_quality_accepted": publication.certification.get("m1_quality_accepted", False),
            },
            required=True,
        )
        session.commit()
        return PlatformModelPublicationReceipt(id=publication.id)


@router.delete(
    "/admin/platform/model-publications/{publication_id}",
    response_model=PlatformModelPublicationReceipt,
)
def withdraw_model(
    publication_id: uuid.UUID,
    user: AuthUser = Depends(require_system_admin),
) -> PlatformModelPublicationReceipt:
    with get_session() as session:
        publication_command(session, "withdraw", {"id": str(publication_id)})
        record_event(
            session=session,
            actor=user,
            event_type="model.publication.withdrawn",
            target_type="model_publication",
            target_id=str(publication_id),
            required=True,
        )
        session.commit()
    return PlatformModelPublicationReceipt(id=publication_id)
