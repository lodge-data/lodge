"""Admin CRUD routes for data quality rules."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.admin_quality.assets import router as assets_router
from backend.api.admin_quality.schemas import (
    QualityRuleCreate,
    QualityRuleListResponse,
    QualityRuleOut,
    QualityRuleUpdate,
)
from backend.api.admin_quality.serializers import to_rule_out
from backend.api.admin_quality.types import quality_rule_type_names
from backend.api.admin_quality.types import router as types_router
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.quality import (
    create_rule,
    delete_rule,
    evaluate_rule,
    latest_run_per_rule,
    list_rules_for_tenant,
    update_rule,
)
from backend.modules.quality.rules import (
    UNSET,
    InvalidRuleScheduleError,
    RuleAssetNotFoundError,
    UnknownRuleTypeError,
)

router = APIRouter(prefix="/admin/quality-rules", tags=["admin", "quality"])
router.include_router(types_router)
router.include_router(assets_router)


@router.get("", response_model=QualityRuleListResponse)
def list_all_rules(
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.ontology.manage", read_tenant_records=True)
    ),
) -> QualityRuleListResponse:
    """Every rule in the tenant, including disabled ones."""
    tenant_id = get_tenant_id()
    include_all_tenants = tenant_id is None
    with get_session() as session:
        rules = list_rules_for_tenant(
            session,
            tenant_id=tenant_id,
            enabled_only=False,
            include_all_tenants=include_all_tenants,
        )
        latest = latest_run_per_rule(
            session,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        return QualityRuleListResponse(
            rules=[to_rule_out(session, r, latest) for r in rules],
            rule_types=quality_rule_type_names(),
        )


@router.post("", response_model=QualityRuleOut, status_code=status.HTTP_201_CREATED)
def create_quality_rule(
    body: QualityRuleCreate,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.ontology.manage", read_tenant_records=True)
    ),
) -> QualityRuleOut:
    tenant_id = get_tenant_id()
    include_all_tenants = tenant_id is None
    actor_id = parse_actor(admin)
    with get_session() as session:
        try:
            rule = create_rule(
                session,
                asset_kind=body.asset_kind,
                asset_id=body.asset_id,
                name=body.name,
                rule_type=body.rule_type,
                config=body.config,
                description=body.description,
                enabled=body.enabled,
                required=body.required,
                schedule_cron=body.schedule_cron,
                created_by=actor_id,
                tenant_id=tenant_id,
            )
        except (UnknownRuleTypeError, InvalidRuleScheduleError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except RuleAssetNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        session.commit()
        session.refresh(rule)
        latest = latest_run_per_rule(
            session,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        return to_rule_out(session, rule, latest)


@router.patch("/{rule_id}", response_model=QualityRuleOut)
def patch_quality_rule(
    rule_id: uuid.UUID,
    body: QualityRuleUpdate,
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.ontology.manage", read_tenant_records=True)
    ),
) -> QualityRuleOut:
    tenant_id = get_tenant_id()
    include_all_tenants = tenant_id is None
    payload = body.model_dump(exclude_unset=True)
    with get_session() as session:
        try:
            rule = update_rule(
                session,
                rule_id,
                name=body.name,
                config=body.config,
                description=body.description,
                enabled=body.enabled,
                required=body.required,
                schedule_cron=payload["schedule_cron"] if "schedule_cron" in payload else UNSET,
                tenant_id=tenant_id,
                include_all_tenants=include_all_tenants,
            )
        except InvalidRuleScheduleError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if rule is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
        session.commit()
        session.refresh(rule)
        latest = latest_run_per_rule(
            session,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        return to_rule_out(session, rule, latest)


@router.post("/{rule_id}/run", response_model=QualityRuleOut)
def run_quality_rule_now(
    rule_id: uuid.UUID,
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.ontology.manage", read_tenant_records=True)
    ),
) -> QualityRuleOut:
    """Evaluate one rule immediately and return its refreshed status."""
    tenant_id = get_tenant_id()
    include_all_tenants = tenant_id is None
    with get_session() as session:
        rule = update_rule(
            session,
            rule_id,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        if rule is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
        evaluate_rule(session, rule)
        session.commit()
        session.refresh(rule)
        latest = latest_run_per_rule(
            session,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        return to_rule_out(session, rule, latest)


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_quality_rule(
    rule_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> None:
    tenant_id = get_tenant_id()
    include_all_tenants = tenant_id is None
    with get_session() as session:
        removed = delete_rule(
            session,
            rule_id,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        if not removed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
        session.commit()
