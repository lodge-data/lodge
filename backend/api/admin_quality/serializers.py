"""Admin quality rule serializers."""

from __future__ import annotations

from typing import Optional

from sqlmodel import Session

from backend.api.admin_quality.schemas import QualityRuleOut
from backend.modules.assets import AssetKind, get_kind, model_for


def asset_label(session: Session, rule) -> Optional[str]:
    """Best-effort human label for the rule's asset."""
    try:
        kind = AssetKind(rule.asset_kind)
        module = get_kind(kind)
        asset = session.get(model_for(kind), rule.asset_id)
    except Exception:
        return None
    if asset is None:
        return None
    value = getattr(asset, module.name_column, None)
    return str(value) if value else None


def to_rule_out(session: Session, rule, latest) -> QualityRuleOut:
    latest_run = latest.get(rule.id)
    return QualityRuleOut(
        id=rule.id,
        asset_kind=rule.asset_kind,
        asset_id=rule.asset_id,
        name=rule.name,
        rule_type=rule.rule_type,
        config=rule.config,
        description=rule.description,
        enabled=rule.enabled,
        required=rule.required,
        schedule_cron=rule.schedule_cron,
        last_scheduled_run_at=rule.last_scheduled_run_at,
        next_scheduled_run_at=rule.next_scheduled_run_at,
        next_retry_at=rule.next_retry_at,
        retry_count=rule.retry_count,
        asset_name=asset_label(session, rule),
        latest_outcome=latest_run.outcome if latest_run else None,
        latest_message=latest_run.message if latest_run else None,
        latest_ran_at=latest_run.ran_at if latest_run else None,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )
