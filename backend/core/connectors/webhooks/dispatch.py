"""Received webhook events start the pipeline that listens for them.

Acceptance stores each event in the connection's inbox and offers it at once;
the scheduler offers the inbox again after crashes, broker outages, or while a
run of the connection is still open.
"""

import functools
import logging
import uuid

from sqlalchemy import or_
from sqlmodel import Session, col

from backend.core.connectors.service_state import connection_in_service
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.connectors.configs import ConnectorConfig

logger = logging.getLogger(__name__)


def receives_webhooks(connector: ConnectorConfig) -> bool:
    from backend.core.connectors.sources import SourceRegistry
    from backend.core.connectors.sources.registry import SourceRegistryError

    try:
        source_cls = SourceRegistry.get(connector.connector_type)
    except SourceRegistryError:
        return False
    return source_cls.receives_webhooks(connector.config_json or {})


@functools.cache
def _always_webhook_types() -> tuple[str, ...]:
    """Registered sources whose provider always pushes events (fixed after import)."""
    from backend.core.connectors.sources import SourceRegistry

    return tuple(
        name
        for name in SourceRegistry.list_types()
        if SourceRegistry.get(name).ALWAYS_RECEIVES_WEBHOOKS
    )


def dispatch_pending_events(session: Session, connector_id: uuid.UUID) -> bool:
    """Start the listening pipeline's run for the connection's unclaimed events.

    Returns False, leaving the events in the inbox unclaimed, when nothing
    listens or a run of the connection is already open; the scheduler offers
    the inbox again on its next tick.
    """
    from backend.modules.managed_pipelines import start_pipeline_run
    from backend.modules.managed_pipelines.dispatch.connector_events import (
        start_connector_event_run,
    )

    connector = session.get(ConnectorConfig, connector_id)
    if (
        connector is None
        or not connection_in_service(connector.status, connector.last_error_kind)
        or not is_main_owned(connector)
        or not receives_webhooks(connector)
    ):
        return False
    with tenant_scope(connector.tenant_id):
        try:
            started = start_connector_event_run(
                session, connector, start_pipeline_run_fn=start_pipeline_run
            )
        except Exception:
            session.rollback()
            raise
        if started:
            session.commit()
        else:
            session.rollback()
        return started


def dispatch_received_events(connector_id: uuid.UUID) -> None:
    from backend.core.db.service_endpoints import service_endpoint_scope
    from backend.core.db.session import get_session

    try:
        with (
            get_session() as session,
            service_endpoint_scope(session, "connector", connector_id),
        ):
            dispatch_pending_events(session, connector_id)
    except Exception:
        # Acceptance already committed. The scheduler offers unclaimed inbox
        # entries again; a run that started is advanced by run recovery.
        logger.exception("Webhook dispatch deferred for connector %s", connector_id)


def recover_pending_events(session: Session, *, limit: int = 100) -> int:
    """Offer unclaimed events again, oldest wait first, to connections that can be read now.

    Only connections with a live listening pipeline and nothing open are
    offered, so a paused or missing listener, or one busy connection, never
    starves the others. Events still claimed by a run that has ended are
    released first.
    """
    from backend.modules.managed_pipelines.dispatch.connector_events import (
        connectors_ready_for_events,
    )
    from backend.modules.managed_pipelines.runs.webhook_claims import (
        release_terminal_run_claims,
    )

    # A run that ended before its sync step took its events over still holds
    # them. Hand them back first so this pass can offer them again.
    if release_terminal_run_claims(session, limit=limit):
        session.commit()
    receives = or_(
        col(ConnectorConfig.config_json)["webhook_enabled"].as_boolean().is_(True),
        col(ConnectorConfig.connector_type).in_(_always_webhook_types()),
    )
    count = 0
    for connector_id in connectors_ready_for_events(session, receives=receives, limit=limit):
        try:
            count += int(dispatch_pending_events(session, connector_id))
        except Exception:
            session.rollback()
            logger.exception("Webhook recovery failed for connector %s", connector_id)
    return count
