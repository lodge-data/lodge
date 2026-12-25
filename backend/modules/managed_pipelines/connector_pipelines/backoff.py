"""Back off pipelines whose connections are failing, the way the provider asked.

A connection that keeps failing transiently, or whose provider asked us to wait
(retry-after), slows every schedule that starts a step syncing it: the next
automatic start is pushed out by the larger of the provider's retry time and exponential backoff
on its consecutive failures, capped at a day. A connection in a terminal error
is skipped outright by ``connector_pipeline_ready``.

Only the connections whose sync steps the schedule actually runs count. A
schedule that starts one branch of a pipeline is not held back by a failing
connection another trigger's branch syncs.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlmodel import Session, col, select

from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNodeType,
    ManagedPipelineTrigger,
)
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.dispatch.trigger_helpers import (
    _trigger_start_node_keys,
    _trigger_target_node_keys,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runs.scope import run_scope_for_nodes

MAX_BACKOFF = timedelta(minutes=1440)
_MAX_DOUBLINGS = 10


def trigger_backoff_until(
    session: Session, trigger: ManagedPipelineTrigger, *, base: timedelta, now: datetime
) -> datetime | None:
    """When the trigger's next automatic start may happen, or None to start now."""
    connector_ids = _connections_trigger_syncs(session, trigger)
    if not connector_ids:
        return None
    connectors = session.exec(
        select(ConnectorConfig).where(col(ConnectorConfig.id).in_(connector_ids))
    ).all()
    return backoff_until(connectors, base=base, now=now)


def _connections_trigger_syncs(session: Session, trigger: ManagedPipelineTrigger) -> set[uuid.UUID]:
    """The connections of the sync steps a run started by ``trigger`` would execute.

    The scope is computed the way the run itself computes it (same start or
    target steps, downstream included). Steps whose earlier output the run
    reuses do not sync, so their connections do not count. A trigger naming
    steps the pipeline no longer has backs off nothing: starting it fails with
    that reason instead.
    """
    definition = session.get(ManagedPipelineDefinition, trigger.definition_id)
    if definition is None:
        return set()
    nodes = definition_nodes(session, definition.id)
    try:
        scope = run_scope_for_nodes(
            session,
            definition=definition,
            nodes=nodes,
            target_node_keys=_trigger_target_node_keys(trigger),
            start_node_keys=_trigger_start_node_keys(session, trigger),
            include_downstream=True,
        )
    except ManagedPipelineValidationError:
        return set()
    connector_ids: set[uuid.UUID] = set()
    for node in nodes:
        if (
            node.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value
            or not node.enabled
            or node.node_key not in scope.runnable_node_keys
            or node.node_key in scope.reused_outputs_by_key
        ):
            continue
        try:
            connector_ids.add(uuid.UUID(str((node.config or {}).get("connector_id"))))
        except ValueError:
            continue
    return connector_ids


def backoff_until(
    connectors: Sequence[ConnectorConfig],
    *,
    base: timedelta,
    now: datetime,
) -> datetime | None:
    until: datetime | None = None
    for connector in connectors:
        candidates = []
        if connector.retry_not_before is not None:
            candidates.append(connector.retry_not_before)
        if connector.consecutive_failures > 0 and connector.last_error_at is not None:
            delay = min(
                base * (2 ** min(connector.consecutive_failures, _MAX_DOUBLINGS)), MAX_BACKOFF
            )
            candidates.append(connector.last_error_at + delay)
        for candidate in candidates:
            candidate = _aware(candidate, now)
            if candidate > now and (until is None or candidate > until):
                until = candidate
    return until


def _aware(value: datetime, reference: datetime) -> datetime:
    if value.tzinfo is None and reference.tzinfo is not None:
        return value.replace(tzinfo=reference.tzinfo)
    return value
