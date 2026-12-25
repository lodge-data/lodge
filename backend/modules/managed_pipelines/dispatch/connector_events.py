"""The one owner of a connection's received webhook events: who listens, claims, releases.

A connection never syncs on its own, events included. Received events wait in
the connection's inbox until a pipeline listens: an enabled ``connector_event``
trigger for the connection, on a non-archived Main pipeline whose automatic
starts are on and which has an enabled sync step for it. When several listen,
the oldest trigger reads the events; other pipelines react to the sync with an
"after sync" trigger.

One run reads one batch. The run claims its batch when it is created, by
writing its id on the events in the same transaction, so a batch belongs to one
run exactly once. The run's sync step reads the events it claimed. When the
sync ends, events it did not process are released back to the inbox; so are
the events of a sync that is resumed.

With no listener, or a paused one, the events stay in the inbox and the
connection says so (``waiting_states``).
"""

from __future__ import annotations

import logging
import typing
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import CursorResult, String, and_, cast, func, or_, update
from sqlmodel import Session, col, select

from backend.core.connectors.service_state import in_service_clause
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineTrigger,
    ManagedPipelineTriggerType,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.connector_pipelines.repository import (
    connector_busy,
    syncs_connector,
)
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.managed_pipelines.dispatch.trigger_helpers import (
    _trigger_start_node_keys,
    _trigger_target_node_keys,
    _utcnow,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError

logger = logging.getLogger(__name__)

#: The most receipts one run reads; the source validates the same bound.
MAX_EVENTS_PER_RUN = 500
#: Exponential backoff base for event runs of a failing connection.
EVENT_BACKOFF_BASE = timedelta(minutes=1)
#: The waiting count stops here; the page says "at least" beyond it.
WAITING_COUNT_CAP = 10_000

StartPipelineRun = Callable[..., Any]


def _unclaimed() -> tuple[Any, ...]:
    return (
        col(ConnectorWebhookEvent.job_id).is_(None),
        col(ConnectorWebhookEvent.pipeline_run_id).is_(None),
        col(ConnectorWebhookEvent.processed_at).is_(None),
    )


def _in_scope(connector: ConnectorConfig) -> tuple[Any, ...]:
    return (
        col(ConnectorWebhookEvent.connector_id) == connector.id,
        col(ConnectorWebhookEvent.project_id) == connector.project_id,
        col(ConnectorWebhookEvent.tenant_id) == connector.tenant_id,
    )


def _listening(connector_id: Any, project_id: Any, tenant_id: Any, *, live: bool) -> Any:
    """Trigger and definition clauses for a listener; ``live`` requires automatic starts on."""
    clauses = [
        ManagedPipelineTrigger.trigger_type == ManagedPipelineTriggerType.CONNECTOR_EVENT.value,
        ManagedPipelineTrigger.enabled == True,  # noqa: E712
        ManagedPipelineTrigger.config["connector_id"].as_string()
        == (
            cast(connector_id, String)
            if not isinstance(connector_id, (str, uuid.UUID))
            else str(connector_id)
        ),
        col(ManagedPipelineDefinition.archived_at).is_(None),
        main_owned_clause(ManagedPipelineDefinition),
        ManagedPipelineDefinition.project_id == project_id,
        col(ManagedPipelineDefinition.tenant_id).is_not_distinct_from(tenant_id),
        syncs_connector(col(ManagedPipelineDefinition.id), connector_id),
    ]
    if live:
        clauses.append(ManagedPipelineDefinition.triggers_enabled == True)  # noqa: E712
    return and_(*clauses)


def _listeners(connector: ConnectorConfig, *, live: bool):
    return (
        select(ManagedPipelineTrigger, ManagedPipelineDefinition)
        .join(
            ManagedPipelineDefinition,
            col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
        )
        .where(_listening(connector.id, connector.project_id, connector.tenant_id, live=live))
        .order_by(col(ManagedPipelineTrigger.created_at), col(ManagedPipelineTrigger.id))
    )


def listening_trigger(
    session: Session, connector: ConnectorConfig
) -> ManagedPipelineTrigger | None:
    """The trigger whose pipeline reads this connection's events now, or None."""
    row = session.exec(_listeners(connector, live=True).limit(1)).first()
    return row[0] if row else None


def start_connector_event_run(
    session: Session,
    connector: ConnectorConfig,
    *,
    start_pipeline_run_fn: StartPipelineRun,
    now: datetime | None = None,
) -> bool:
    """Start one run of the listening pipeline and claim the oldest unclaimed batch for it.

    Returns False, leaving the events unclaimed, when no pipeline listens, a
    run or sync of the connection is open, or the connection is backing off
    after failures. The caller commits.
    """
    from backend.modules.managed_pipelines.connector_pipelines.backoff import backoff_until
    from backend.modules.managed_pipelines.connector_pipelines.dispatch import (
        connector_pipeline_ready,
    )

    trigger = listening_trigger(session, connector)
    if trigger is None:
        return False
    now = now or _utcnow()
    # Locks the connection row (skip-locked) and refuses while any run or sync
    # of the connection is open, so concurrent dispatchers start one run.
    if not connector_pipeline_ready(session, trigger):
        return False
    if backoff_until([connector], base=EVENT_BACKOFF_BASE, now=now) is not None:
        return False
    event_ids = list(
        session.exec(
            select(ConnectorWebhookEvent.event_id)
            .where(*_in_scope(connector), *_unclaimed())
            .order_by(col(ConnectorWebhookEvent.received_at), col(ConnectorWebhookEvent.event_id))
            .limit(MAX_EVENTS_PER_RUN)
            .with_for_update()
        ).all()
    )
    if not event_ids:
        return False
    project = session.get(Project, trigger.project_id)
    if project is None:
        return False
    try:
        run = start_pipeline_run_fn(
            session,
            project=project,
            definition_id=trigger.definition_id,
            trigger_id=trigger.id,
            trigger_reason=ManagedPipelineTriggerType.CONNECTOR_EVENT.value,
            advance_immediately=False,
            service_identity="connector_event",
            run_key=f"connector-event:{trigger.id}:{uuid.uuid4()}",
            input_fingerprints={"triggered_at": now.isoformat()},
            target_node_keys=_trigger_target_node_keys(trigger),
            start_node_keys=_trigger_start_node_keys(session, trigger),
            include_downstream=True,
            now=now,
        )
    except ManagedPipelineConflictError as exc:
        logger.info("connector event trigger %s skipped: %s", trigger.id, exc)
        return False
    claimed = typing.cast(
        CursorResult[Any],
        session.execute(
            update(ConnectorWebhookEvent)
            .where(*_in_scope(connector), *_unclaimed())
            .where(col(ConnectorWebhookEvent.event_id).in_(event_ids))
            .values(pipeline_run_id=run.id)
        ),
    ).rowcount
    if claimed != len(event_ids):
        raise ManagedPipelineConflictError("these webhook events were claimed by another run")
    queue_pipeline_advance(session, run)
    trigger.last_fire_at = now
    session.add(trigger)
    return True


def run_event_ids(session: Session, connector: ConnectorConfig, run_id: uuid.UUID) -> list[str]:
    """The unprocessed events the run claimed for this connection, oldest first."""
    if current_project_branch_id() is not None:
        return []
    return list(
        session.exec(
            select(ConnectorWebhookEvent.event_id)
            .where(*_in_scope(connector))
            .where(col(ConnectorWebhookEvent.pipeline_run_id) == run_id)
            .where(col(ConnectorWebhookEvent.processed_at).is_(None))
            .order_by(col(ConnectorWebhookEvent.received_at), col(ConnectorWebhookEvent.event_id))
        ).all()
    )


def release_job_events(session: Session, job: IngestionJob) -> int:
    """Return the events a finished or resumed sync did not process to the inbox."""
    # Branch syncs cannot claim the Main-only webhook inbox.
    if current_project_branch_id() is not None:
        return 0
    if job.connector_id is None:
        return 0
    owned = [col(ConnectorWebhookEvent.job_id) == job.id]
    if job.pipeline_run_id is not None:
        owned.append(col(ConnectorWebhookEvent.pipeline_run_id) == job.pipeline_run_id)
    return typing.cast(
        CursorResult[Any],
        session.execute(
            update(ConnectorWebhookEvent)
            .where(
                col(ConnectorWebhookEvent.connector_id) == job.connector_id,
                col(ConnectorWebhookEvent.project_id) == job.project_id,
                col(ConnectorWebhookEvent.tenant_id).is_not_distinct_from(job.tenant_id),
                col(ConnectorWebhookEvent.processed_at).is_(None),
                or_(*owned),
            )
            .values(pipeline_run_id=None, job_id=None)
        ),
    ).rowcount


def connectors_ready_for_events(session: Session, *, receives: Any, limit: int) -> list[uuid.UUID]:
    """Connections with unclaimed events, a live listener and nothing open, oldest wait first.

    A connection nobody listens to, or whose listener is paused, is skipped, so
    its backlog cannot crowd out connections that can be read now.
    """
    listened_to = (
        select(ManagedPipelineTrigger.id)
        .join(
            ManagedPipelineDefinition,
            col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
        )
        .where(
            _listening(
                col(ConnectorConfig.id),
                col(ConnectorConfig.project_id),
                col(ConnectorConfig.tenant_id),
                live=True,
            )
        )
        .exists()
    )
    return list(
        session.exec(
            select(ConnectorWebhookEvent.connector_id)
            .join(
                ConnectorConfig,
                col(ConnectorConfig.id) == col(ConnectorWebhookEvent.connector_id),
            )
            .where(*_unclaimed())
            .where(in_service_clause())
            .where(main_owned_clause(ConnectorConfig))
            .where(receives)
            .where(listened_to)
            .where(~connector_busy(col(ConnectorConfig.id)))
            .group_by(col(ConnectorWebhookEvent.connector_id))
            .order_by(func.min(col(ConnectorWebhookEvent.received_at)))
            .limit(limit)
        ).all()
    )


@dataclass(frozen=True)
class WaitingState:
    """Events a connection holds that no running pipeline reads yet."""

    count: int
    capped: bool
    reason: str  # "no_listener" | "listener_paused"
    pipeline_id: uuid.UUID | None


def waiting_states(
    session: Session, connectors: Iterable[ConnectorConfig]
) -> dict[uuid.UUID, WaitingState]:
    """Why each connection's received input is waiting, for connections where it is."""
    from backend.modules.managed_pipelines.nodes.connectors import is_live_connector_type

    states: dict[uuid.UUID, WaitingState] = {}
    for connector in connectors:
        live_source = is_live_connector_type(connector.connector_type)
        count, capped = (
            _ledger_waiting(session, connector)
            if live_source
            else _inbox_waiting(session, connector)
        )
        if count == 0:
            continue
        state = _listener_state(session, connector, live_source=live_source)
        if state is not None:
            states[connector.id] = WaitingState(count, capped, *state)
    return states


def _inbox_waiting(session: Session, connector: ConnectorConfig) -> tuple[int, bool]:
    from backend.core.connectors.webhooks.dispatch import receives_webhooks

    if not receives_webhooks(connector):
        return 0, False
    ids = session.exec(
        select(ConnectorWebhookEvent.event_id)
        .where(*_in_scope(connector), *_unclaimed())
        .limit(WAITING_COUNT_CAP + 1)
    ).all()
    return min(len(ids), WAITING_COUNT_CAP), len(ids) > WAITING_COUNT_CAP


def _ledger_waiting(session: Session, connector: ConnectorConfig) -> tuple[int, bool]:
    from backend.modules.machine_intake.sources import endpoint_for
    from backend.modules.machine_intake.window import count_unread

    endpoint = endpoint_for(session, connector)
    if endpoint is None:
        return 0, False
    count = count_unread(
        session, connector_id=connector.id, endpoint_id=endpoint.id, cap=WAITING_COUNT_CAP + 1
    )
    return min(count, WAITING_COUNT_CAP), count > WAITING_COUNT_CAP


def _listener_state(
    session: Session, connector: ConnectorConfig, *, live_source: bool
) -> tuple[str, uuid.UUID | None] | None:
    """None when a pipeline reads the input now; else why not, and the paused pipeline."""
    if live_source:
        query = (
            select(ManagedPipelineTrigger, ManagedPipelineDefinition)
            .join(
                ManagedPipelineDefinition,
                col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
            )
            .where(ManagedPipelineTrigger.trigger_type == ManagedPipelineTriggerType.STREAM.value)
            .where(ManagedPipelineTrigger.enabled == True)  # noqa: E712
            .where(ManagedPipelineTrigger.config["connector_id"].as_string() == str(connector.id))
            .where(col(ManagedPipelineDefinition.archived_at).is_(None))
            .where(main_owned_clause(ManagedPipelineDefinition))
            .where(ManagedPipelineDefinition.project_id == connector.project_id)
            .where(syncs_connector(col(ManagedPipelineDefinition.id), connector.id))
            .order_by(col(ManagedPipelineTrigger.created_at))
        )
    else:
        query = _listeners(connector, live=False)
    rows = session.exec(query).all()
    if any(definition.triggers_enabled for _trigger, definition in rows):
        return None
    if rows:
        return "listener_paused", rows[0][1].id
    return "no_listener", None
