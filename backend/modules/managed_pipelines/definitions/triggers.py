"""Trigger rows and first-fire scheduling for pipeline definitions."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, select

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineExternalTriggerDelivery,
    ManagedPipelineNodeSpec,
    ManagedPipelineNodeType,
    ManagedPipelineTrigger,
    ManagedPipelineTriggerSpec,
    ManagedPipelineTriggerType,
)
from backend.modules.managed_pipelines.cron_schedule import cron_next_fire_at
from backend.modules.managed_pipelines.definitions.state import definition_triggers
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


def _create_trigger_rows(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> list[ManagedPipelineTrigger]:
    rows: list[ManagedPipelineTrigger] = []
    now = datetime.now(timezone.utc)
    for trigger in triggers:
        row = ManagedPipelineTrigger(
            tenant_id=definition.tenant_id,
            definition_id=definition.id,
            project_id=definition.project_id,
            trigger_key=trigger.trigger_key,
            trigger_type=trigger.trigger_type,
            display_name=trigger.display_name or trigger.trigger_key,
            config=trigger.config,
            enabled=trigger.enabled,
            next_fire_at=_initial_next_fire_at(trigger, now),
        )
        session.add(row)
        rows.append(row)
    session.flush()
    return rows


_SCHEDULES = {ManagedPipelineTriggerType.INTERVAL.value, ManagedPipelineTriggerType.CRON.value}


def scope_legacy_schedules(
    triggers: Sequence[ManagedPipelineTriggerSpec],
    nodes: Sequence[ManagedPipelineNodeSpec],
) -> list[ManagedPipelineTriggerSpec]:
    """Turn a schedule's legacy ``connector_id`` label into explicit start steps.

    Schedules moved off connections carried the connection's id and started at
    its sync steps. A save keeps that scope as ``start_node_keys`` and drops the
    label, so pipelines saved before migration 0784 strips the rest still save.
    A label no step matches is refused: dropping it would widen the schedule to
    the whole pipeline.
    """
    scoped: list[ManagedPipelineTriggerSpec] = []
    for trigger in triggers:
        config = dict(trigger.config or {})
        if trigger.trigger_type not in _SCHEDULES or "connector_id" not in config:
            scoped.append(trigger)
            continue
        connector_id = str(config.pop("connector_id") or "")
        if "start_node_keys" not in config and "target_node_keys" not in config:
            keys = sorted(
                node.node_key
                for node in nodes
                if node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value
                and str((node.config or {}).get("connector_id") or "") == connector_id
            )
            if not keys:
                raise ManagedPipelineValidationError(
                    f"Schedule {trigger.trigger_key!r} names connection {connector_id}, which "
                    "no step of this pipeline syncs. Choose the steps it starts at."
                )
            config["start_node_keys"] = keys
        scoped.append(trigger.model_copy(update={"config": config}))
    return deduplicate_triggers(scoped)


_DEDUPABLE_TRIGGER_TYPES = frozenset(
    {
        ManagedPipelineTriggerType.INTERVAL.value,
        ManagedPipelineTriggerType.CRON.value,
        ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
    }
)


def deduplicate_triggers(
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> list[ManagedPipelineTriggerSpec]:
    """Collapse duplicate schedule or connector-completion triggers with identical config.

    External/webhook and manual triggers are left untouched so distinct secrets
    and delivery histories are preserved. When an identical schedule or
    connector-completion trigger appears more than once (for example after
    repeated branch recreations), keep one copy—preferring an enabled copy if
    any duplicate is enabled.
    """
    deduped: list[ManagedPipelineTriggerSpec] = []
    seen_index: dict[tuple[str, str], int] = {}
    for trigger in triggers:
        if trigger.trigger_type not in _DEDUPABLE_TRIGGER_TYPES:
            deduped.append(trigger)
            continue
        signature = (
            trigger.trigger_type,
            json.dumps(trigger.config or {}, sort_keys=True, separators=(",", ":")),
        )
        prior_idx = seen_index.get(signature)
        if prior_idx is None:
            seen_index[signature] = len(deduped)
            deduped.append(trigger)
        elif trigger.enabled and not deduped[prior_idx].enabled:
            deduped[prior_idx] = trigger
    return deduped


def _with_default_trigger(
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> list[ManagedPipelineTriggerSpec]:
    if triggers:
        return list(triggers)
    return [
        ManagedPipelineTriggerSpec(
            trigger_key="manual",
            trigger_type=ManagedPipelineTriggerType.MANUAL.value,
            display_name="Trigger",
            config={"system_default": True},
            enabled=True,
        )
    ]


def _sync_trigger_rows(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    triggers: Sequence[ManagedPipelineTriggerSpec],
) -> list[ManagedPipelineTrigger]:
    """Update trigger rows by stable key so credentials and delivery links survive edits."""
    existing = {row.trigger_key: row for row in definition_triggers(session, definition.id)}
    next_rows: list[ManagedPipelineTrigger] = []
    now = datetime.now(timezone.utc)
    for spec in triggers:
        row = existing.pop(spec.trigger_key, None)
        if row is None or row.trigger_type != spec.trigger_type:
            if row is not None:
                _delete_trigger_row(session, row)
                # The replacement reuses the key, so the delete goes first.
                session.flush()
            row = ManagedPipelineTrigger(
                tenant_id=definition.tenant_id,
                definition_id=definition.id,
                project_id=definition.project_id,
                trigger_key=spec.trigger_key,
                trigger_type=spec.trigger_type,
                display_name=spec.display_name or spec.trigger_key,
                config=spec.config,
                enabled=spec.enabled,
                next_fire_at=_initial_next_fire_at(spec, now),
            )
        else:
            row.display_name = spec.display_name or spec.trigger_key
            row.config = spec.config
            row.enabled = spec.enabled
            row.next_fire_at = _initial_next_fire_at(spec, now)
        session.add(row)
        next_rows.append(row)
    for removed in existing.values():
        _delete_trigger_row(session, removed)
    session.flush()
    return next_rows


def _delete_trigger_row(session: Session, row: ManagedPipelineTrigger) -> None:
    """Delete a start condition, unless outside calls it received are on record.

    Accepted deliveries are the audit trail of what started past runs and
    cannot be deleted, so a webhook that received any stays. It can be
    turned off instead.
    """
    delivered = session.scalars(
        select(ManagedPipelineExternalTriggerDelivery.id)
        .where(ManagedPipelineExternalTriggerDelivery.trigger_id == row.id)
        .limit(1)
    ).first()
    if delivered is not None:
        raise ManagedPipelineValidationError(
            f"Start condition {row.display_name or row.trigger_key!r} has received outside "
            "calls, which are kept as the record of the runs they started. Turn it off "
            "instead of removing it or changing what starts it."
        )
    session.delete(row)


def _initial_next_fire_at(
    trigger: ManagedPipelineTriggerSpec,
    now: datetime,
) -> Optional[datetime]:
    if not trigger.enabled:
        return None
    if trigger.next_fire_at is not None:
        return trigger.next_fire_at
    if trigger.trigger_type == ManagedPipelineTriggerType.INTERVAL.value:
        minutes = int((trigger.config or {}).get("interval_minutes") or 0)
        if minutes <= 0:
            return None
        return now + timedelta(minutes=minutes)
    if trigger.trigger_type == ManagedPipelineTriggerType.CRON.value:
        schedule = str((trigger.config or {}).get("schedule") or "")
        if not schedule:
            return None
        # Same zone-aware evaluation the dispatch loop uses, so the FIRST
        # fire lands at the operator's local time too - not 9am UTC for a
        # 9am-local schedule until the second fire corrects it.
        return cron_next_fire_at(
            schedule, str((trigger.config or {}).get("timezone") or "").strip(), now
        )
    return None
