"""CRUD + listing helpers for ``data_quality_rules``.

Separate from the evaluator so a rule change doesn't require the
evaluator module to load. Validation of the per-type
config shape stays on the evaluator side too — it owns interpretation.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from croniter import croniter  # type: ignore[import-untyped]
from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets import AssetKind, model_for

ValidRuleType = Literal[
    "not_null",
    "unique",
    "range",
    "regex",
    "row_count_delta",
    "freshness",
    "referential_integrity",
    "custom_sql",
]

RULE_TYPES: tuple[ValidRuleType, ...] = (
    "not_null",
    "unique",
    "range",
    "regex",
    "row_count_delta",
    "freshness",
    "referential_integrity",
    "custom_sql",
)


class UnknownRuleTypeError(ValueError):
    """Raised when a caller passes a ``rule_type`` that no evaluator
    can dispatch on. Kept at the CRUD layer so the admin UI can
    surface a clear error before the evaluator ever runs."""


class InvalidRuleScheduleError(ValueError):
    """Raised when a per-rule cron schedule cannot be parsed."""


class RuleAssetNotFoundError(ValueError):
    """Raised when a tenant-scoped rule points at an inaccessible asset."""


UNSET = object()


def _tenant_id_for_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
) -> uuid.UUID | None:
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise RuleAssetNotFoundError("Asset not found")
    direct_tenant_id = getattr(asset, "tenant_id", None)
    if direct_tenant_id is not None:
        return direct_tenant_id
    project_id = getattr(asset, "project_id", None)
    if project_id is None:
        return None
    project = session.get(Project, project_id)
    if project is None:
        raise RuleAssetNotFoundError("Asset not found")
    return project.tenant_id


def _validate_type(rule_type: str) -> None:
    if rule_type not in RULE_TYPES:
        raise UnknownRuleTypeError(
            f"Unknown rule_type {rule_type!r}. Valid types: {', '.join(RULE_TYPES)}"
        )


def _validate_schedule(schedule_cron: Optional[str]) -> None:
    if schedule_cron is None:
        return
    try:
        croniter(schedule_cron)
    except Exception as exc:
        raise InvalidRuleScheduleError(f"Invalid schedule_cron {schedule_cron!r}") from exc


def create_rule(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    name: str,
    rule_type: str,
    config: Optional[dict[str, Any]] = None,
    description: Optional[str] = None,
    enabled: bool = True,
    required: bool = False,
    schedule_cron: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> DataQualityRule:
    """Insert one new rule.

    Raises :class:`UnknownRuleTypeError` if the rule_type isn't one the
    evaluator knows — the error surfaces before the row lands so the
    admin UI gives immediate feedback.
    """
    _validate_type(rule_type)
    _validate_schedule(schedule_cron)
    asset_tenant_id = _tenant_id_for_asset(session, asset_kind=asset_kind, asset_id=asset_id)
    if tenant_id is None:
        tenant_id = asset_tenant_id
    elif asset_tenant_id is not None and asset_tenant_id != tenant_id:
        raise RuleAssetNotFoundError("Asset not found")
    rule = DataQualityRule(
        tenant_id=tenant_id,
        asset_kind=asset_kind.value,
        asset_id=asset_id,
        name=name,
        rule_type=rule_type,
        config=config,
        description=description,
        enabled=enabled,
        required=required,
        schedule_cron=schedule_cron,
        created_by=created_by,
    )
    session.add(rule)
    session.flush()
    return rule


def update_rule(
    session: Session,
    rule_id: uuid.UUID,
    *,
    name: Optional[str] = None,
    config: Optional[dict[str, Any]] = None,
    description: Optional[str] = None,
    enabled: Optional[bool] = None,
    required: Optional[bool] = None,
    schedule_cron: Any = UNSET,
    tenant_id: Optional[uuid.UUID] = None,
    include_all_tenants: bool = False,
) -> Optional[DataQualityRule]:
    """Partial update keyed on id + tenant_id (tenant scope enforced
    on the read). Returns ``None`` if no row matched."""
    stmt = select(DataQualityRule).where(col(DataQualityRule.id) == rule_id)
    if not include_all_tenants and tenant_id is None:
        stmt = stmt.where(col(DataQualityRule.tenant_id).is_(None))
    elif not include_all_tenants:
        stmt = stmt.where(col(DataQualityRule.tenant_id) == tenant_id)
    rule = session.scalars(stmt).one_or_none()
    if rule is None:
        return None
    if name is not None:
        rule.name = name
    if config is not None:
        rule.config = config
    if description is not None:
        rule.description = description
    if enabled is not None:
        rule.enabled = enabled
    if required is not None:
        rule.required = required
    if schedule_cron is not UNSET:
        _validate_schedule(schedule_cron)
        rule.schedule_cron = schedule_cron
        rule.next_scheduled_run_at = None
        rule.next_retry_at = None
        rule.retry_count = 0
    session.add(rule)
    session.flush()
    return rule


def delete_rule(
    session: Session,
    rule_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    include_all_tenants: bool = False,
) -> bool:
    """Hard-delete a rule. Returns ``True`` if something was removed.

    Rule history (``quality_runs``) is preserved — the evaluator's
    run rows carry denormalized rule metadata so post-delete
    forensics still work."""
    stmt = select(DataQualityRule).where(col(DataQualityRule.id) == rule_id)
    if not include_all_tenants and tenant_id is None:
        stmt = stmt.where(col(DataQualityRule.tenant_id).is_(None))
    elif not include_all_tenants:
        stmt = stmt.where(col(DataQualityRule.tenant_id) == tenant_id)
    rule = session.scalars(stmt).one_or_none()
    if rule is None:
        return False
    session.delete(rule)
    session.flush()
    return True


def list_rules_for_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[DataQualityRule]:
    """Every rule attached to one asset, newest first."""
    stmt = (
        select(DataQualityRule)
        .where(col(DataQualityRule.asset_kind) == asset_kind.value)
        .where(col(DataQualityRule.asset_id) == asset_id)
        .order_by(col(DataQualityRule.created_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(DataQualityRule.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataQualityRule.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())


def list_rules_for_tenant(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    enabled_only: bool = False,
    include_all_tenants: bool = False,
) -> list[DataQualityRule]:
    """Every rule in the tenant — feeds the evaluator's run loop.

    ``enabled_only=True`` is the evaluator's default; admin listings
    pass ``False`` so disabled rules stay visible.
    """
    stmt = select(DataQualityRule).order_by(col(DataQualityRule.created_at).asc())
    if not include_all_tenants and tenant_id is None:
        stmt = stmt.where(col(DataQualityRule.tenant_id).is_(None))
    elif not include_all_tenants:
        stmt = stmt.where(col(DataQualityRule.tenant_id) == tenant_id)
    if enabled_only:
        stmt = stmt.where(col(DataQualityRule.enabled).is_(True))
    return list(session.scalars(stmt).all())


def list_due_rules_for_tenant(
    session: Session,
    *,
    now: datetime,
    tenant_id: Optional[uuid.UUID] = None,
    include_all_tenants: bool = False,
    limit: int = 2000,
) -> list[DataQualityRule]:
    """Enabled rules due for a scheduled run or retry.

    ``next_retry_at`` takes precedence: evaluator errors retry on their
    backoff schedule instead of waiting for the next normal cron slot.
    Rules without state are due immediately so existing installations
    begin recording schedules without a backfill job.
    """
    stmt = (
        select(DataQualityRule)
        .where(col(DataQualityRule.enabled).is_(True))
        .where(
            (
                col(DataQualityRule.next_retry_at).isnot(None)
                & (col(DataQualityRule.next_retry_at) <= now)
            )
            | (
                col(DataQualityRule.next_retry_at).is_(None)
                & (
                    col(DataQualityRule.next_scheduled_run_at).is_(None)
                    | (col(DataQualityRule.next_scheduled_run_at) <= now)
                )
            )
        )
        .order_by(
            col(DataQualityRule.next_retry_at).nulls_last(),
            col(DataQualityRule.next_scheduled_run_at).nulls_first(),
            col(DataQualityRule.created_at).asc(),
        )
        .limit(limit)
    )
    if include_all_tenants:
        return list(session.scalars(stmt).all())
    if tenant_id is None:
        stmt = stmt.where(col(DataQualityRule.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataQualityRule.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())
