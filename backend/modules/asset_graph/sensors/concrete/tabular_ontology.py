"""Tabular ontology rematerialization from DataTable materialization."""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent
from backend.modules.asset_graph.core.downstream_policy import should_dispatch_downstreams
from backend.modules.asset_graph.sensors import SensorDispatchRequest, sensor
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_DISABLED,
    compile_ontology_contract_for_event,
    is_unmapped_datatable,
    record_blocked_ontology_projection,
)
from backend.modules.ontology.projection.runner import (
    projection_requests_for_datatable_event,
    resolve_projection_policy_for_event,
)

logger = logging.getLogger(__name__)


@sensor(
    name="tabular-ontology-on-datatable-materialized",
    triggers=["datatable.materialized"],
    targets=["tabular_ontology", "tabular_agent_entities"],
    description=(
        "Materializes active ontology mappings and row-agent projections whose source "
        "DataTable was freshly materialized."
    ),
)
def tabular_ontology_on_datatable_materialized(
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
        target_asset_key="tabular_ontology",
    ):
        return ()
    policy = resolve_projection_policy_for_event(
        session, event, target_asset_key="tabular_ontology"
    )
    contract = compile_ontology_contract_for_event(
        session,
        event,
        target_asset_key="tabular_ontology",
        resolved_policy=policy,
    )
    if contract.mode == CONTRACT_MODE_DISABLED:
        return ()
    if is_unmapped_datatable(contract):
        # Nobody has put this table on the Data Map. That is the normal state
        # of a synced table, not a broken projection, so it records no blocked
        # run and raises no warning; pipelines report it as a note.
        return ()
    if contract.blocking_errors:
        record_blocked_ontology_projection(session, event=event, contract=contract)
        return ()
    return projection_requests_for_datatable_event(session, event, policy=policy)


__all__ = ["tabular_ontology_on_datatable_materialized"]
