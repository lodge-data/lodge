"""Update a record a related-entity collection already has.

The registry merges a mention into what the record holds: it keeps a number,
and joins two texts. That is right for a value only Lodge has. A value a
person or an operation owns, or one a source holds, has one answer that Lodge
and the source must share, so it is written as an operation's own instead.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sqlmodel import Session

from backend.core.ontology.registry.core import merge_entity
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.action_changes import (
    record_action_dated_changes,
    refuse_history_clears,
)
from backend.modules.ontology.entity_profiles.hand_edits import (
    PersonDecision,
    owned_property_names,
)
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.operations.authority import run_write_authority
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.property_writes.action_writes import ActionPropertyPlan
from backend.modules.ontology.source_writeback.cells import property_sources


@dataclass(frozen=True)
class ReusedRecords:
    """What is known about a collection's existing records before any is written."""

    owned: Mapping[uuid.UUID, frozenset[str]] = field(default_factory=dict)
    #: Records whose profile this run may not read, so whose owners it cannot tell.
    withheld: frozenset[uuid.UUID] = frozenset()

    @classmethod
    def load(cls, session: Session, entities: list[Entity]) -> ReusedRecords:
        return cls(
            owned=owned_property_names(session, entities),
            withheld=frozenset(
                withheld_record_ids(session, AssetKind.ENTITY, [entity.id for entity in entities])
            ),
        )


def update_reused_entity(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity: Entity,
    records: ReusedRecords,
    name: str,
    plan: ActionPropertyPlan,
    identity: Mapping[str, str],
    decisions: Mapping[str, PersonDecision],
    envelope: ProjectionEnvelope | None,
    effective_at: datetime,
) -> tuple[Entity, list[str]]:
    """Write one item's values to ``entity``; its working row and the names not applied."""
    known_as = entity.id
    entity = ensure_branch_entity(session, entity)
    refuse_history_clears(plan, entity)
    names = [*plan.flat, *plan.dated]
    owned = {
        *records.owned.get(known_as, frozenset()),
        *(key for key, sources in property_sources(session, entity, names).items() if sources),
        *(plan.flat if known_as in records.withheld else ()),
    }
    actor_id = run.executed_by or run.approved_by or run.proposed_by
    merge_entity(
        session,
        entity,
        name,
        new_properties={
            **{key: value for key, value in plan.flat.items() if key not in owned},
            **identity,
        },
        new_context="Updated by a governed ontology operation.",
        projection_envelope=envelope,
        count_mention=False,
    )
    record_action_dated_changes(
        session,
        entity,
        changes={key: change for key, change in plan.dated.items() if key not in owned},
        actor_id=actor_id,
        operation_run_id=run.id,
        projection_envelope=envelope,
    )
    decided = {
        **{key: value for key, value in plan.flat.items() if key in owned},
        **{
            key: {"value": change.value, "valid_from": change.valid_from.isoformat()}
            for key, change in plan.dated.items()
            if key in owned
        },
    }
    if not decided:
        return entity, []
    written = apply_action_writeback(
        session,
        entity,
        authority=run_write_authority(session, run),
        properties=decided,
        actor_id=actor_id,
        operation_run_id=run.id,
        projection_envelope=envelope,
        effective_at=effective_at,
        person_decisions=decisions,
    )
    return entity, sorted(written.not_applied)


__all__ = ["ReusedRecords", "update_reused_entity"]
