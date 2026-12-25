"""Private helpers backing managed-pipeline trigger dispatch."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.clients.redis import get_redis
from backend.core.project_branches.namespace import branch_mutable_key
from backend.models.assets.materializations import AssetMaterialization
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines import (
    ManagedPipelineNode,
    ManagedPipelineNodeType,
    ManagedPipelineRun,
    ManagedPipelineRunStatus,
    ManagedPipelineTrigger,
    ManagedPipelineTriggerType,
)
from backend.modules.assets import AssetKind
from backend.modules.lineage.access import load_project_ids
from backend.modules.managed_pipelines.cron_schedule import cron_next_fire_at
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

logger = logging.getLogger(__name__)
STREAM_BOOTSTRAP_RETRY_SECONDS = 300
STREAM_DEBOUNCE_SECONDS = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _has_open_stream_run_for_definition(
    session: Session,
    trigger: ManagedPipelineTrigger,
) -> bool:
    return (
        session.exec(
            select(ManagedPipelineRun.id)
            .where(ManagedPipelineRun.definition_id == trigger.definition_id)
            .where(ManagedPipelineRun.trigger_reason == ManagedPipelineTriggerType.STREAM.value)
            .where(
                col(ManagedPipelineRun.status).in_(
                    [
                        ManagedPipelineRunStatus.PENDING.value,
                        ManagedPipelineRunStatus.RUNNING.value,
                    ]
                )
            )
            .limit(1)
        ).first()
        is not None
    )


def _stream_definition_dispatch_lock_key(definition_id: uuid.UUID) -> str:
    return branch_mutable_key("lodge:pipeline_stream_dispatch", definition_id)


def _acquire_stream_definition_dispatch_lock(definition_id: uuid.UUID) -> bool:
    try:
        return bool(
            get_redis().set(
                _stream_definition_dispatch_lock_key(definition_id),
                "1",
                nx=True,
                ex=STREAM_DEBOUNCE_SECONDS,
            )
        )
    except Exception:
        logger.exception("Failed to acquire stream definition dispatch lock for %s", definition_id)
        return True


def _release_stream_definition_dispatch_lock(definition_id: uuid.UUID) -> None:
    try:
        get_redis().delete(_stream_definition_dispatch_lock_key(definition_id))
    except Exception:
        logger.exception("Failed to release stream definition dispatch lock for %s", definition_id)


def _has_recent_stream_run_for_definition(
    session: Session,
    trigger: ManagedPipelineTrigger,
    now: datetime,
) -> bool:
    cutoff = _as_utc(now) - timedelta(seconds=STREAM_DEBOUNCE_SECONDS)
    return (
        session.exec(
            select(ManagedPipelineRun.id)
            .where(ManagedPipelineRun.definition_id == trigger.definition_id)
            .where(ManagedPipelineRun.trigger_reason == ManagedPipelineTriggerType.STREAM.value)
            .where(col(ManagedPipelineRun.created_at) >= cutoff)
            .where(
                col(ManagedPipelineRun.status).in_(
                    [
                        ManagedPipelineRunStatus.PENDING.value,
                        ManagedPipelineRunStatus.RUNNING.value,
                        ManagedPipelineRunStatus.SUCCEEDED.value,
                    ]
                )
            )
            .limit(1)
        ).first()
        is not None
    )


def _stream_connector_has_open_sync(session: Session, trigger: ManagedPipelineTrigger) -> bool:
    connector_id = (trigger.config or {}).get("connector_id")
    if not connector_id:
        return False
    try:
        parsed_connector_id = uuid.UUID(str(connector_id))
    except (TypeError, ValueError):
        return False
    return _has_nonstale_open_connector_sync(session, {parsed_connector_id})


def _has_nonstale_open_connector_sync(
    session: Session,
    connector_ids: set[uuid.UUID],
) -> bool:
    if not connector_ids:
        return False
    jobs = session.exec(
        select(IngestionJob)
        .where(col(IngestionJob.connector_id).in_(connector_ids))
        .where(col(IngestionJob.status).in_(["pending", "running"]))
        .limit(10)
    ).all()
    return bool(jobs)


def _stream_definition_has_open_connector_sync(
    session: Session,
    trigger: ManagedPipelineTrigger,
    *,
    except_connector_id: uuid.UUID | None = None,
) -> bool:
    connector_ids: set[uuid.UUID] = set()
    node_configs = session.exec(
        select(ManagedPipelineNode.config)
        .where(ManagedPipelineNode.definition_id == trigger.definition_id)
        .where(ManagedPipelineNode.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value)
    ).all()
    for config in node_configs:
        if not isinstance(config, dict):
            continue
        raw_connector_id = config.get("connector_id")
        if not raw_connector_id:
            continue
        try:
            connector_id = uuid.UUID(str(raw_connector_id))
        except (TypeError, ValueError):
            continue
        if except_connector_id is not None and connector_id == except_connector_id:
            continue
        connector_ids.add(connector_id)
    if not connector_ids:
        return False
    return _has_nonstale_open_connector_sync(session, connector_ids)


def _next_fire_at(trigger: ManagedPipelineTrigger, now: datetime) -> Optional[datetime]:
    config = trigger.config or {}
    if trigger.trigger_type == ManagedPipelineTriggerType.INTERVAL.value:
        minutes = int(config.get("interval_minutes") or 0)
        if minutes <= 0:
            raise ManagedPipelineValidationError("interval trigger has invalid interval_minutes")
        return now + timedelta(minutes=minutes)
    if trigger.trigger_type == ManagedPipelineTriggerType.CRON.value:
        return cron_next_fire_at(
            str(config.get("schedule") or ""),
            str(config.get("timezone") or "").strip(),
            now,
        )
    if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value:
        raw_seconds = config.get("bootstrap_retry_seconds")
        seconds = int(raw_seconds or STREAM_BOOTSTRAP_RETRY_SECONDS)
        if seconds <= 0:
            raise ManagedPipelineValidationError(
                "stream trigger has invalid bootstrap_retry_seconds"
            )
        return now + timedelta(seconds=seconds)
    return None


def _latest_trigger_materialization(
    session: Session,
    trigger: ManagedPipelineTrigger,
    *,
    now: datetime,
) -> AssetMaterialization | None:
    config = trigger.config or {}
    try:
        asset_kind = str(config["asset_kind"])
        asset_id = _coerce_uuid(config["asset_id"], "asset_id")
    except (KeyError, ManagedPipelineValidationError):
        logger.warning("upstream materialization trigger %s has invalid config", trigger.id)
        return None
    try:
        kind = AssetKind(asset_kind)
    except ValueError:
        kind = None
    if kind is not None:
        project_id = load_project_ids(session, [(kind, asset_id)]).get((kind, asset_id))
        if project_id != trigger.project_id:
            logger.warning(
                "upstream materialization trigger %s points at an asset outside its project",
                trigger.id,
            )
            return None
    stmt = (
        select(AssetMaterialization)
        .where(col(AssetMaterialization.asset_kind) == asset_kind)
        .where(col(AssetMaterialization.asset_id) == asset_id)
        .where(col(AssetMaterialization.emitted_at) <= now)
        .order_by(
            col(AssetMaterialization.emitted_at).desc(),
            col(AssetMaterialization.id).desc(),
        )
        .limit(1)
    )
    if trigger.tenant_id is None:
        stmt = stmt.where(col(AssetMaterialization.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetMaterialization.tenant_id) == trigger.tenant_id)
    materialization = session.scalars(stmt).one_or_none()
    if materialization is None:
        return None
    if trigger.last_fire_at is not None and _as_utc(materialization.emitted_at) <= _as_utc(
        trigger.last_fire_at
    ):
        return None
    return materialization


def _trigger_target_node_keys(
    trigger: ManagedPipelineTrigger,
) -> list[str]:
    raw_keys = (trigger.config or {}).get("target_node_keys")
    if not isinstance(raw_keys, list):
        return []
    return [key.strip() for key in (str(item) for item in raw_keys) if key.strip()]


def _trigger_start_node_keys(
    session: Session,
    trigger: ManagedPipelineTrigger,
) -> list[str]:
    config = trigger.config or {}
    if "target_node_keys" in config:
        return []
    raw_keys = config.get("start_node_keys")
    if isinstance(raw_keys, list):
        return [key.strip() for key in (str(item) for item in raw_keys) if key.strip()]

    # A trigger that follows a connection starts at the steps that sync it.
    # Schedules name their start steps; one still carrying a legacy
    # connector_id label (written before migration 0784 strips them) keeps
    # starting at that connection's steps, never the whole pipeline.
    if trigger.trigger_type not in {
        ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
        ManagedPipelineTriggerType.CONNECTOR_EVENT.value,
        ManagedPipelineTriggerType.STREAM.value,
        ManagedPipelineTriggerType.INTERVAL.value,
        ManagedPipelineTriggerType.CRON.value,
    }:
        return []
    connector_id = str(config.get("connector_id") or "").strip()
    if not connector_id:
        return []

    nodes = session.scalars(
        select(ManagedPipelineNode).where(
            ManagedPipelineNode.definition_id == trigger.definition_id,
            ManagedPipelineNode.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value,
        )
    ).all()
    return [
        node.node_key
        for node in nodes
        if str((node.config or {}).get("connector_id") or "").strip() == connector_id
    ]


def _schedule_label_matches_no_step(session: Session, trigger: ManagedPipelineTrigger) -> bool:
    """A schedule labelled with a connection none of the pipeline's steps syncs.

    Starting it would run the whole pipeline instead of that connection's
    steps, so the scheduler holds it instead.
    """
    config = trigger.config or {}
    return (
        trigger.trigger_type
        in {ManagedPipelineTriggerType.INTERVAL.value, ManagedPipelineTriggerType.CRON.value}
        and bool(str(config.get("connector_id") or "").strip())
        and "start_node_keys" not in config
        and "target_node_keys" not in config
        and not _trigger_start_node_keys(session, trigger)
    )


def _coerce_uuid(value: Any, field_name: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field_name} must be a UUID") from exc


__all__ = [
    "STREAM_BOOTSTRAP_RETRY_SECONDS",
    "STREAM_DEBOUNCE_SECONDS",
    "_acquire_stream_definition_dispatch_lock",
    "_as_utc",
    "_coerce_uuid",
    "_has_nonstale_open_connector_sync",
    "_has_open_stream_run_for_definition",
    "_has_recent_stream_run_for_definition",
    "_latest_trigger_materialization",
    "_next_fire_at",
    "_release_stream_definition_dispatch_lock",
    "_stream_connector_has_open_sync",
    "_stream_definition_dispatch_lock_key",
    "_stream_definition_has_open_connector_sync",
    "_trigger_start_node_keys",
    "_trigger_target_node_keys",
    "_utcnow",
]
