"""Document chunk downstream sensors.

Entity extraction and document vectors both consume chunk rows.
The trigger therefore belongs on ``document.chunks.materialized``
rather than on ``document.ingested``: ingestion and explicit
rematerialization both converge on the same chunk-ready event.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.config import settings
from backend.core.llm.dispatch import has_active_agent
from backend.models.events.domain_events import DomainEvent
from backend.modules.asset_graph.core.downstream_policy import should_dispatch_downstreams
from backend.modules.asset_graph.sensors import SensorDispatchRequest, sensor
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_DISABLED,
    compile_ontology_contract_for_event,
    is_unconfigured_document,
    record_blocked_ontology_projection,
)
from backend.modules.ontology.projection.runner import (
    projection_request_for_document_entities_event,
)

logger = logging.getLogger(__name__)


@sensor(
    name="document-downstreams-on-chunks-materialized",
    triggers=["document.chunks.materialized"],
    targets=["document.vectors", "entities"],
    description=(
        "Runs per-document downstream assets after chunk rows are created or rematerialized."
    ),
)
def document_downstreams_on_chunks_materialized(
    *,
    event: DomainEvent,
    session: Session,
) -> tuple[SensorDispatchRequest, ...]:
    """Dispatch downstream document assets for the changed document.

    ``include_upstream=False`` is intentional: the event is emitted
    only after chunks are already fresh, so rerunning
    ``document.chunks`` here would create a feedback loop.
    """
    if event.asset_id is None:
        logger.warning("document.chunks.materialized event %s has no asset_id", event.id)
        return ()
    partition_key = str(event.asset_id)
    requests = []
    if should_dispatch_downstreams(
        event,
        session=session,
        target_asset_key="document.vectors",
    ):
        requests.append(
            SensorDispatchRequest(
                asset_key="document.vectors",
                partition_key=partition_key,
                include_upstream=False,
            )
        )
    source = (event.payload or {}).get("source")
    if should_dispatch_downstreams(
        event,
        session=session,
        target_asset_key="entities",
    ) and (settings.auto_extract_entities or source != "ingestion_pipeline"):
        contract = compile_ontology_contract_for_event(
            session,
            event,
            target_asset_key="entities",
        )
        if contract.mode == CONTRACT_MODE_DISABLED or is_unconfigured_document(contract):
            # A document nobody set up for extraction is not a broken
            # projection, so it records no blocked run and raises no warning.
            return tuple(requests)
        if contract.blocking_errors:
            record_blocked_ontology_projection(session, event=event, contract=contract)
        else:
            entity_request = projection_request_for_document_entities_event(session, event)
            if entity_request is not None and has_active_agent(session):
                requests.append(entity_request)
    return tuple(requests)


@sensor(
    name="document-vectors-on-branch-merge",
    triggers=["asset.branch_merged"],
    targets=["document.vectors"],
    description="Rebuilds Main's document vectors after a branch document is merged.",
)
def document_vectors_on_branch_merge(
    *,
    event: DomainEvent,
    session: Session,
) -> tuple[SensorDispatchRequest, ...]:
    del session
    if event.asset_kind != AssetKind.DOCUMENT.value or event.asset_id is None:
        return ()
    return (
        SensorDispatchRequest(
            asset_key="document.vectors",
            partition_key=str(event.asset_id),
            include_upstream=False,
        ),
    )


__all__ = [
    "document_downstreams_on_chunks_materialized",
    "document_vectors_on_branch_merge",
]
