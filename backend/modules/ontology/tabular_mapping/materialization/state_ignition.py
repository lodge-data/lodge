"""Give freshly materialized operational objects their initial state.

The seam between ETL and operations. ``ensure_object_state`` was only ever
called from operation paths -- an action's ``create_entity`` effect, a run
transition, or an operator reaching for it by hand -- so an operational object
that arrived from a DataTable was born with no state row at all.

That breaks the first link of every lifecycle. Entering the initial state is
the one transition with no predecessor, and it is what a ``state_entered``
rule watches for. Without it a materialized object is inert: no rule can fire
for it, nothing is watching it, and the only way to start it is for somebody
to enumerate its id by hand and set the state through the agent. That is
exactly what operators were doing, hundreds of ids at a time.

Only types that declare a state machine are touched. A world type, or an
operational type whose ``operational_config`` declares no states, is left
alone -- there is no state to put it in, and inventing one would be worse
than leaving it stateless.
"""

from __future__ import annotations

import uuid
from typing import Iterable

from sqlmodel import Session

from backend.modules.ontology.operations.object_state import (
    active_entity_type_named,
    initial_state_for_type,
)
from backend.modules.ontology.operations.object_state_bulk import enter_initial_states


def declared_initial_state(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> str | None:
    """The state this type's live machine starts objects in, or None.

    Resolved once for the whole batch; ``ensure_object_state`` resolves the
    same thing per entity from the same active (non-deprecated) definition.
    """
    definition = active_entity_type_named(
        session, tenant_id=tenant_id, project_id=project_id, name=entity_type
    )
    if definition is None:
        return None
    config = definition.operational_config or {}
    # An initial_state is what the object is assigned. A declared state list
    # without one leaves nothing to assign, so both must be present.
    if not (config.get("initial_state") and config.get("states")):
        return None
    return initial_state_for_type(definition)


def initialize_operational_states(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    entity_ids: Iterable[uuid.UUID],
) -> int:
    """Put every stateless entity of ``entity_type`` into its initial state.

    Returns the number of objects ignited. Idempotent: an entity that already
    carries a state row is left as it is, so re-materializing the same table
    does not re-fire the lifecycle.
    """
    ids = entity_ids if isinstance(entity_ids, list) else list(entity_ids)
    if not ids:
        return 0
    initial_state = declared_initial_state(
        session, project_id=project_id, tenant_id=tenant_id, entity_type=entity_type
    )
    if initial_state is None:
        return 0
    return enter_initial_states(
        session,
        entity_ids=ids,
        project_id=project_id,
        tenant_id=tenant_id,
        initial_state=initial_state,
    )


__all__ = ["declared_initial_state", "initialize_operational_states"]
