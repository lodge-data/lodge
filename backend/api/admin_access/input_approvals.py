"""Accountable approval of existing content and exact mapping source revisions."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.exc import DBAPIError

from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.auth.tenant_capabilities import has_tenant_capability, require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access import input_approvals as approvals
from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleError, get_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.workers.access_governance import kick_access_governance

router = APIRouter()


class InputApprovalRequest(BaseModel):
    model_config = {"extra": "forbid"}
    expected_version: int = Field(ge=1)
    source_kind: Literal["existing", "mapping", "table_rows"]
    mapping_id: uuid.UUID | None = None
    materialization_id: uuid.UUID | None = None
    table_id: uuid.UUID | None = None
    expected_transaction_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def exact_source(self):
        if self.source_kind == "table_rows":
            if (
                self.table_id is None
                or self.mapping_id is not None
                or self.materialization_id is not None
            ):
                raise ValueError("A table review requires one exact table source")
            return self
        if self.table_id is not None or self.expected_transaction_id is not None:
            raise ValueError("Record approval cannot name a table source")
        if (self.source_kind == "mapping") != (
            self.mapping_id is not None and self.materialization_id is not None
        ):
            raise ValueError("A mapping approval requires its exact mapping and input revision")
        if self.source_kind == "existing" and (
            self.mapping_id is not None or self.materialization_id is not None
        ):
            raise ValueError("Existing input approval cannot name a mapping")
        return self


@router.get("/projects/{project_id}/rules/{rule_id}/table-input-sources")
def table_input_sources(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.table_row_review import (
        list_table_row_review_sources,
    )

    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            get_rule(session, project_id, rule_id)
            return {"sources": list_table_row_review_sources(session, project_id, rule_id)}
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc


@router.get("/projects/{project_id}/rules/{rule_id}/inputs")
def list_input_approvals(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            get_rule(session, project_id, rule_id)
        except RuleError as exc:
            raise translate(exc) from exc
        return {"approvals": approvals.listed_approvals(session, project_id, rule_id)}


@router.post("/projects/{project_id}/rules/{rule_id}/inputs")
def request_input_approval(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    body: InputApprovalRequest,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            stored = get_rule(session, project_id, rule_id)
            if not stored.enabled or stored.version != body.expected_version:
                raise RuleConflict("Review the current enabled rule before approving its inputs")
            table_rows = (
                isinstance(stored.rule, ClassificationRule) and stored.rule.target == "table_rows"
            )
            if table_rows != (body.source_kind == "table_rows"):
                raise RuleConflict("Choose the current rule's exact source type")
            if table_rows:
                from backend.modules.permissions.data_access.table_row_review import (
                    enqueue_table_row_review,
                )

                assert body.table_id is not None
                job = enqueue_table_row_review(
                    session,
                    project_id,
                    body.table_id,
                    body.expected_transaction_id,
                    actor.user_id,
                    rule_id=rule_id,
                    expected_rule_version=body.expected_version,
                )
                audit(
                    session,
                    user,
                    "access.table_input_review",
                    "access_rule",
                    rule_id,
                    {
                        "table_id": str(body.table_id),
                        "job_id": str(job["id"]),
                        "transaction_id": str(body.expected_transaction_id)
                        if body.expected_transaction_id
                        else None,
                    },
                )
                session.commit()
                kick_access_governance()
                return {"job_id": job["id"]}
            identifier = approvals.request_input_approval(
                session,
                project_id,
                actor,
                stored,
                body.source_kind,
                body.mapping_id,
                body.materialization_id,
            )
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.inputs.approval_requested",
            "access_rule",
            rule_id,
            {
                "project_id": str(project_id),
                "approval_id": str(identifier),
                "version": body.expected_version,
                "source_kind": body.source_kind,
            },
        )
        session.commit()
        kick_access_governance()
        return {"approval_id": identifier}


@router.post("/projects/{project_id}/rules/{rule_id}/inputs/{approval_id}/revoke")
def revoke_input_approval(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    approval_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, bool]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            stored = get_rule(session, project_id, rule_id)
            changed = approvals.revoke_input_approval(
                session, project_id, actor, stored, approval_id
            )
            if not changed:
                raise HTTPException(status_code=404, detail="Input approval not found")
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.inputs.approval_revoked",
            "access_rule",
            rule_id,
            {"project_id": str(project_id), "approval_id": str(approval_id)},
        )
        session.commit()
        kick_access_governance()
        return {"revoked": True}


@router.get("/projects/{project_id}/waiting-sheets")
def waiting_sheets(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """Records hidden until someone confirms a sheet, grouped by sheet."""
    from backend.modules.permissions.data_access.source_trust import waiting_sources

    actor = None
    if has_tenant_capability(user, "access.rules.write"):
        try:
            actor = accountable_actor(user)
        except HTTPException:
            actor = None
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            return waiting_sources(session, project_id, actor)
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc


@router.post("/projects/{project_id}/waiting-sheets/{key}/confirm")
def confirm_waiting_sheet(
    project_id: uuid.UUID,
    key: str = Path(min_length=1, max_length=64),
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Confirm one sheet for every access rule waiting on it, as this person."""
    from backend.modules.permissions.data_access.source_trust import confirm_sheet

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            result = confirm_sheet(session, project_id, actor, key)
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.inputs.sheet_confirmed",
            "project",
            project_id,
            {"sheet": key, **result},
        )
        session.commit()
        kick_access_governance()
        return result


@router.get("/projects/{project_id}/held-items")
def held_project_items(
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: list[uuid.UUID] = Query(min_length=1, max_length=200),
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """Which of these items are hidden until someone confirms a sheet change.

    A held item reads as "not found" everywhere. Pages ask this to say why
    instead, only for people who may see access settings.
    """
    from backend.modules.permissions.data_access.source_trust import held_items

    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        return {"held": [str(item) for item in held_items(session, project_id, kind, ids)]}
