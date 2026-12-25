"""Projection provenance for operator-authored relationship repairs."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session

from backend.core.ontology.provenance.properties import (
    record_relationship_property_provenance,
    value_fingerprint,
    value_type,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)


def record_manual_relationship_interval_edit(
    session: Session,
    *,
    relationship: EntityRelationship,
    actor_id: uuid.UUID | None,
    actor_email: str | None,
    previous_valid_from: datetime | None,
    previous_valid_to: datetime | None,
) -> tuple[uuid.UUID, dict[str, dict[str, str | None]]]:
    """Record a valid-time repair without discarding the prior assertion."""

    edit_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        project_id=relationship.project_id,
        tenant_id=relationship.tenant_id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=relationship.from_entity_id,
        trigger_kind="manual_relationship_interval_edit",
        projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
        write_scope=(
            f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:relationship_interval:{relationship.id}:{edit_id}"
        ),
        actor_id=actor_id,
        metadata={
            "manual_edit_id": str(edit_id),
            "relationship_id": str(relationship.id),
            "fields": ["valid_from", "valid_to"],
        },
        stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    fingerprints: dict[str, dict[str, str | None]] = {}
    for name, previous, current in (
        ("valid_from", previous_valid_from, relationship.valid_from),
        ("valid_to", previous_valid_to, relationship.valid_to),
    ):
        record_relationship_property_provenance(
            session,
            project_id=relationship.project_id,
            entity_id=relationship.from_entity_id,
            relationship_id=relationship.id,
            property_name=name,
            value=current,
            source_kind=AssetKind.ENTITY,
            source_id=relationship.from_entity_id,
            tenant_id=relationship.tenant_id,
            emitter={
                "kind": "manual_relationship_interval_edit",
                "manual_edit_id": str(edit_id),
                "actor_id": str(actor_id) if actor_id is not None else None,
                "actor_email": actor_email,
                "previous_value_fingerprint": value_fingerprint(previous),
                "previous_value_type": value_type(previous),
            },
            projection_envelope=envelope,
        )
        fingerprints[name] = {
            "before": value_fingerprint(previous),
            "after": value_fingerprint(current),
        }
    complete_projection_run(
        session,
        run,
        metadata={"manual_edit_id": str(edit_id), "fields_recorded": 2},
    )
    return run.id, fingerprints


__all__ = ["record_manual_relationship_interval_edit"]
