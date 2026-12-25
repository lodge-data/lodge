"""Network mapping invalidation from DataTable materialization."""

from __future__ import annotations

import logging

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.events.domain_events import DomainEvent
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.asset_graph.assets.network_mapping import NETWORK_MAPPINGS_PARTITION_SPEC
from backend.modules.asset_graph.core.downstream_policy import should_dispatch_downstreams
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.sensors import SensorDispatchRequest, sensor

logger = logging.getLogger(__name__)


@sensor(
    name="network-mappings-on-datatable-materialized",
    triggers=["datatable.materialized"],
    targets=["network_mapping"],
    description=(
        "Revalidates network mappings whose node or edge DataTable was freshly materialized."
    ),
)
def network_mappings_on_datatable_materialized(
    *,
    event: DomainEvent,
    session: Session,
) -> tuple[SensorDispatchRequest, ...]:
    if event.asset_id is None:
        logger.warning("datatable.materialized event %s has no asset_id", event.id)
        return ()
    if not should_dispatch_downstreams(
        event,
        session=session,
        target_asset_key="network_mapping",
    ):
        return ()

    stmt = (
        select(NetworkMapping)
        .where(
            or_(
                col(NetworkMapping.node_table_id) == event.asset_id,
                col(NetworkMapping.edge_table_id) == event.asset_id,
            )
        )
        .where(col(NetworkMapping.archived_at).is_(None))
        .order_by(col(NetworkMapping.id).asc())
    )
    if event.tenant_id is None:
        stmt = stmt.where(col(NetworkMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(NetworkMapping.tenant_id) == event.tenant_id)

    requests: list[SensorDispatchRequest] = []
    for mapping in session.scalars(stmt).all():
        add_partition_key(session, NETWORK_MAPPINGS_PARTITION_SPEC, str(mapping.id))
        requests.append(
            SensorDispatchRequest(
                asset_key="network_mapping",
                partition_key=str(mapping.id),
                include_upstream=False,
            )
        )
    return tuple(requests)


__all__ = ["network_mappings_on_datatable_materialized"]
