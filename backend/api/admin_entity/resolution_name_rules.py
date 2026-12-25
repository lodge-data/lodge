"""Approved per-name resolution rules: suggestion report and batch approval.

Rules live on the resolution contract, so approving them mints a new contract
version. Changes apply as a BATCH for that reason: settling twelve names should
produce one version, not twelve.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology.identity_resolution.name_rules import (
    InvalidNameRuleError,
    active_contract,
    alias_candidates,
    apply_name_rules,
    name_group_report,
    name_rules_for,
    stored_name_rules,
)

_PREFIX = "/admin/entity-resolution-name-rules"

router = APIRouter(prefix=_PREFIX, tags=["admin", "ontology"])

MAX_REPORT_GROUPS = 500
MAX_RULES_PER_CALL = 200


class NameRuleChange(BaseModel):
    name: str = Field(min_length=1)
    # None removes the rule for that name.
    decision: Optional[str] = None
    note: Optional[str] = None
    # Other names denoting the same entity. Only valid on a same_entity rule,
    # and it absorbs any standalone rule on those names.
    aliases: Optional[list[str]] = None


class NameRuleBatch(BaseModel):
    project_id: uuid.UUID
    entity_type_name: str = Field(min_length=1, max_length=64)
    changes: list[NameRuleChange] = Field(min_length=1, max_length=MAX_RULES_PER_CALL)
    approved_via: str = "human"


@router.get("/report")
def name_rule_report(
    project_id: uuid.UUID = Query(),
    entity_type_name: str = Query(),
    limit: int = Query(default=50, ge=1, le=MAX_REPORT_GROUPS),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Duplicate name groups ranked by the adjudication they would cost."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.identity_resolution.read")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        entity_type = entity_type_name.strip().lower()
        contract = active_contract(
            session,
            tenant_id=scoped_tenant_id,
            project_id=project_id,
            entity_type_name=entity_type,
        )
        report = name_group_report(
            session,
            tenant_id=scoped_tenant_id,
            project_id=project_id,
            entity_type_name=entity_type,
            limit=limit,
            offset=offset,
            rules=name_rules_for(contract),
        )
        candidates = alias_candidates(
            session,
            tenant_id=scoped_tenant_id,
            project_id=project_id,
            entity_type_name=entity_type,
        )
        report["alias_families"] = candidates.families
        report["alias_family_scan"] = candidates.scan_summary()
        report["contract_version"] = contract.version if contract else None
        return report


@router.get("")
def get_name_rules(
    project_id: uuid.UUID = Query(),
    entity_type_name: str = Query(),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.identity_resolution.read")
        project = verify_project_access(session, project_id, user)
        contract = active_contract(
            session,
            tenant_id=project.tenant_id or tenant_id,
            project_id=project_id,
            entity_type_name=entity_type_name.strip().lower(),
        )
        return {
            "contract_version": contract.version if contract else None,
            "rules": stored_name_rules(contract),
        }


@router.put("")
def put_name_rules(
    body: NameRuleBatch,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        # Govern, matching the catalog's description of this capability --
        # "change how records are matched into a single entity" -- and matching
        # resume_resolution_run and the resolution audit, which already gate on
        # it. This route calls apply_name_rules with approved_by/approved_via: it
        # is an approval that silently changes which records merge across the
        # whole project. NARROWING, deliberately: it drops the rare stored
        # "editor" role, since storage_project_role collapses ordinary members to
        # "viewer" and only the access-request and seed paths ever store editor.
        verify_project_capability(
            session, body.project_id, user, "ontology.identity_resolution.configure"
        )
        project = verify_project_access(session, body.project_id, user)
        try:
            contract, applied = apply_name_rules(
                session,
                tenant_id=project.tenant_id or tenant_id,
                project_id=body.project_id,
                entity_type_name=body.entity_type_name.strip().lower(),
                changes=[change.model_dump() for change in body.changes],
                approved_by=uuid.UUID(str(user.user_id)),
                approved_via=body.approved_via,
            )
        except InvalidNameRuleError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        payload = {"contract_version": contract.version, "rules": applied}
        session.commit()
        return payload


__all__ = ["NameRuleBatch", "NameRuleChange", "router"]
