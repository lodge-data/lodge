"""Per-asset data quality view.

``GET /api/assets/{kind}/{id}/quality`` returns the rule set + recent
run history + latest-per-rule snapshot for one asset. Drives the
per-asset quality tab on entity/document/datatable info pages and
the on-demand "run now" button.

Access is gated via :func:`verify_project_access` on the asset's
project — same pattern as the lineage endpoint. While the caller's
tenant_id is still always NULL, the service helpers pick that up.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind, model_for
from backend.modules.quality import (
    evaluate_rule,
    latest_run_per_rule,
    list_rules_for_asset,
    runs_for_asset,
)

router = APIRouter(prefix="/assets", tags=["quality"])


class QualityRuleOut(BaseModel):
    id: uuid.UUID
    name: str
    rule_type: str
    config: Optional[dict[str, Any]]
    description: Optional[str]
    enabled: bool
    required: bool


class QualityRunOut(BaseModel):
    id: uuid.UUID
    rule_id: Optional[uuid.UUID]
    rule_name: str
    rule_type: str
    outcome: str
    metric: Optional[dict[str, Any]]
    message: Optional[str]
    ran_at: datetime


class AssetQualityResponse(BaseModel):
    rules: list[QualityRuleOut]
    runs: list[QualityRunOut]
    # ``latest_by_rule[rule_id]`` is the most recent run for that
    # rule — absent when the rule has never been evaluated. Keyed on
    # rule id so the frontend can pair each rule to its status chip
    # without scanning ``runs``.
    latest_by_rule: dict[str, QualityRunOut]


def _to_rule_out(rule) -> QualityRuleOut:
    return QualityRuleOut(
        id=rule.id,
        name=rule.name,
        rule_type=rule.rule_type,
        config=rule.config,
        description=rule.description,
        enabled=rule.enabled,
        required=rule.required,
    )


def _to_run_out(run) -> QualityRunOut:
    return QualityRunOut(
        id=run.id,
        rule_id=run.rule_id,
        rule_name=run.rule_name,
        rule_type=run.rule_type,
        outcome=run.outcome,
        metric=run.metric,
        message=run.message,
        ran_at=run.ran_at,
    )


@router.get(
    "/{kind}/{asset_id}/quality",
    response_model=AssetQualityResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_quality(
    kind: AssetKind,
    asset_id: uuid.UUID,
    history_limit: int = Query(default=50, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> AssetQualityResponse:
    """Rules + recent runs + latest snapshot for one asset."""
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        project = verify_project_access(
            session, asset.project_id, user, capability="asset.read.metadata"
        )
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        rules = list_rules_for_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        runs = runs_for_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
            limit=history_limit,
        )
        latest = latest_run_per_rule(session, tenant_id=project.tenant_id)
        latest_for_asset = {
            str(rule.id): _to_run_out(latest[rule.id]) for rule in rules if rule.id in latest
        }

        return AssetQualityResponse(
            rules=[_to_rule_out(r) for r in rules],
            runs=[_to_run_out(r) for r in runs],
            latest_by_rule=latest_for_asset,
        )


@router.post(
    "/{kind}/{asset_id}/quality/run",
    response_model=AssetQualityResponse,
    status_code=status.HTTP_200_OK,
)
def run_asset_quality(
    kind: AssetKind,
    asset_id: uuid.UUID,
    history_limit: int = Query(default=50, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> AssetQualityResponse:
    """Evaluate every enabled rule on this asset right now + return
    the refreshed view. ``evaluate_rule`` is fail-isolated so one
    broken rule doesn't stop the loop — the bad one lands as
    ``error`` and the rest still run."""
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        project = verify_project_access(
            session, asset.project_id, user, capability="asset.read.metadata"
        )
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_irb_active(
            session,
            asset.project_id,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )

        rules = list_rules_for_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        for rule in rules:
            if rule.enabled:
                evaluate_rule(session, rule)
        session.commit()

        runs = runs_for_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
            limit=history_limit,
        )
        latest = latest_run_per_rule(session, tenant_id=project.tenant_id)
        latest_for_asset = {
            str(rule.id): _to_run_out(latest[rule.id]) for rule in rules if rule.id in latest
        }

        return AssetQualityResponse(
            rules=[_to_rule_out(r) for r in rules],
            runs=[_to_run_out(r) for r in runs],
            latest_by_rule=latest_for_asset,
        )
