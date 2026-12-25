"""Review the exact protected sources before a resolution is applied."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.resolution_authority import (
    require_resolution_authority,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleError, get_rule
from backend.workers.access_governance import kick_access_governance

router = APIRouter()


class PreviewRequest(BaseModel):
    model_config = {"extra": "forbid"}
    expected_version: int = Field(ge=1)
    revision_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def exact_source(self):
        if (self.revision_id is None) == (self.run_id is None):
            raise ValueError("Choose one resolution result or identifier run")
        return self


class ApprovalRequest(BaseModel):
    model_config = {"extra": "forbid"}
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.get("/projects/{project_id}/resolution-sources")
def resolution_sources(
    project_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    q: str = Query(default="", max_length=200),
    source_kind: Literal["revision", "claims"] = "revision",
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        query = (
            "SELECT id,coalesce(label,'Resolution '||revision_number::text) AS name,"
            "revision_number,status,count(*) OVER() AS total FROM entity_graph_revisions "
            "WHERE project_id=:p AND coalesce(label,'Resolution '||revision_number::text) "
            "ILIKE :q ORDER BY revision_number DESC,id LIMIT 25 OFFSET :offset"
            if source_kind == "revision"
            else "SELECT id,'Identifiers: '||entity_type_name AS name,status,created_at,"
            "count(*) OVER() AS total FROM entity_resolution_runs "
            "WHERE project_id=:p AND status NOT IN ('queued','running','cancelling') "
            "AND entity_type_name ILIKE :q ORDER BY created_at DESC,id LIMIT 25 OFFSET :offset"
        )
        rows = (
            session.execute(
                text(query),
                {"p": project_id, "q": f"%{q}%", "offset": offset},
            )
            .mappings()
            .all()
        )
        return {
            "sources": [{k: v for k, v in row.items() if k != "total"} for row in rows],
            "total": rows[0]["total"] if rows else 0,
        }


@router.get("/projects/{project_id}/rules/{rule_id}/resolution-inputs")
def list_resolution_reviews(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            get_rule(session, project_id, rule_id)
        except RuleError as exc:
            raise translate(exc) from exc
        return session.scalar(
            text("SELECT lodge_resolution_input_reviews(:p,:r,25,:offset)"),
            {"p": project_id, "r": rule_id, "offset": offset},
        )


@router.post("/projects/{project_id}/rules/{rule_id}/resolution-inputs")
def preview_resolution_inputs(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: PreviewRequest,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            stored = get_rule(session, project_id, rule_id)
            if not stored.enabled or stored.version != body.expected_version:
                raise RuleConflict("Review the current enabled rule before reviewing its sources")
            require_resolution_authority(session, project_id, actor.user_id)
            authorize_configuration_write(
                session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
            )
            receiver = (
                "lodge_request_resolution_claim_review"
                if body.run_id
                else "lodge_request_resolution_input_review"
            )
            review = session.scalar(
                text(f"SELECT {receiver}(:p,:r,:v,:source)"),
                {
                    "p": project_id,
                    "r": rule_id,
                    "v": body.expected_version,
                    "source": body.run_id or body.revision_id,
                },
            )
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.resolution_input_preview",
            "access_rule",
            rule_id,
            {
                "revision_id": str(body.revision_id) if body.revision_id else None,
                "run_id": str(body.run_id) if body.run_id else None,
                "review_id": str(review),
            },
        )
        session.commit()
    kick_access_governance()
    return {"id": review}


@router.post("/projects/{project_id}/rules/{rule_id}/resolution-inputs/{review_id}/approve")
def approve_resolution_inputs(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    review_id: uuid.UUID,
    body: ApprovalRequest,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            get_rule(session, project_id, rule_id)
            require_resolution_authority(session, project_id, actor.user_id)
            authorize_configuration_write(
                session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
            )
            job = session.scalar(
                text("SELECT lodge_approve_resolution_input_review(:p,:r,:review,:digest)"),
                {
                    "p": project_id,
                    "r": rule_id,
                    "review": review_id,
                    "digest": body.evidence_digest,
                },
            )
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.resolution_input_approve",
            "access_rule",
            rule_id,
            {"review_id": str(review_id), "job_id": str(job), "digest": body.evidence_digest},
        )
        session.commit()
    kick_access_governance()
    return {"job_id": job}


@router.post("/projects/{project_id}/rules/{rule_id}/resolution-inputs/{review_id}/revoke")
def revoke_resolution_inputs(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    review_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, bool]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            get_rule(session, project_id, rule_id)
            require_resolution_authority(session, project_id, actor.user_id)
            authorize_configuration_write(
                session, project_id, actor.user_id, operation="rules", targets=[str(rule_id)]
            )
            revoked = session.scalar(
                text("SELECT lodge_revoke_resolution_input_review(:p,:r,:review)"),
                {"p": project_id, "r": rule_id, "review": review_id},
            )
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.resolution_input_revoke",
            "access_rule",
            rule_id,
            {"review_id": str(review_id)},
        )
        session.commit()
        return {"revoked": bool(revoked)}
