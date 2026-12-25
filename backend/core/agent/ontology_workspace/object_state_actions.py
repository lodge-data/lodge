"""Bulk operational state assignment for the ontology workspace agent tool.

Extracted from ``control_tool.py``, which is well over the hand-authored size
limit; this is the good-faith reduction owed for adding behavior to it.

State assignment now routes through ``record_state_transition`` like every
other state writer, so an agent-driven move produces a history row and an
event that rules can react to. Writing ``row.state`` here directly used to
leave the dwell timestamp stale and the transition invisible.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.core.agent.ontology_workspace.shared import (
    _ontology_definition_locator,
    _uuid,
)
from backend.core.agent.provenance import provenance_marker
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind


def set_object_states(self: Any, tool_input: dict[str, Any]) -> Any:
    """Bulk-initialize lifecycle states on materialized entities.

    Atomic: every assignment validates against the entity's declared
    operational states or nothing persists. Governed transitions
    remain the operations' job; this exists so a freshly
    materialized world enters its state machines at the correct
    current state instead of everything sitting at initial_state.
    """
    from backend.modules.ontology.operations import OperationValidationError
    from backend.modules.ontology.operations.object_state import (
        ensure_branch_entity,
        ensure_object_state,
        record_state_transition,
        validate_entity_state,
    )

    raw = tool_input.get("state_assignments")
    filter_type = tool_input.get("entity_type")
    allow_override = tool_input.get("allow_override") is True
    with self._session_factory() as session:
        project = self._require_admin_write(session)
        workspace = self._anchor_workspace(session, tool_input)
        if raw is None and isinstance(filter_type, str) and filter_type.strip():
            # Filter form. Naming 500 uuids to say "put this type's stateless
            # objects into their initial state" forced the caller to page a
            # set it was shrinking with its own writes -- ids dropped out of
            # the "unset" predicate as they were set, so OFFSET walked off the
            # end and the work looked finished when it was not. The server
            # knows the set; it should do the expansion.
            raw = _stateless_assignments(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type=filter_type.strip(),
                state=tool_input.get("state"),
            )
            if not raw:
                return {
                    "action": "set_object_states",
                    "updated_count": 0,
                    "remaining_unset": 0,
                    "note": (
                        f"every {filter_type.strip()} object already has a state, "
                        "or the type declares no state machine to put one in"
                    ),
                }
        if not isinstance(raw, list) or not raw:
            raise ValueError("state_assignments (non-empty array) or entity_type is required")
        if len(raw) > 500:
            raise ValueError("state_assignments is capped at 500 per call")
        withheld = agent_hidden_ids(
            session,
            project.id,
            AssetKind.ENTITY,
            {
                entity_id
                for item in raw
                if isinstance(item, dict)
                for entity_id in [_optional_uuid(item.get("entity_id"))]
                if entity_id is not None
            },
        )
        updated: list[dict[str, Any]] = []
        type_counts: dict[str, int] = {}
        try:
            for index, item in enumerate(raw):
                if not isinstance(item, dict):
                    raise ValueError(f"state_assignments[{index}] must be an object")
                entity = session.get(Entity, _uuid(item.get("entity_id"), "entity_id"))
                if (
                    entity is None
                    or entity.id in withheld
                    or entity.project_id != self._project_id
                    or entity.tenant_id != project.tenant_id
                ):
                    raise ValueError(
                        f"state_assignments[{index}].entity_id is not an entity in this project"
                    )
                state = str(item.get("state") or "").strip()
                try:
                    validate_entity_state(session, entity, state)
                except OperationValidationError as exc:
                    raise ValueError(
                        f"state_assignments[{index}] ({entity.canonical_name}): {exc}"
                    ) from exc
                # Setting state on a Main-owned entity from a branch has to
                # fork the entity first; ensure_branch_entity also rewires
                # the adjacent edges so the branch graph stays coherent.
                entity = ensure_branch_entity(session, entity)
                row = ensure_object_state(
                    session,
                    entity,
                    actor_kind="user",
                    actor_id=self._user_id,
                )
                if row.updated_by_operation_run_id is not None and not allow_override:
                    raise ValueError(
                        f"state_assignments[{index}] "
                        f"({entity.canonical_name}): state was set by a "
                        "governed operation run - overriding it bypasses "
                        "governance; ask the operator, then resend with "
                        "allow_override: true"
                    )
                # Through the shared helper: an agent-driven move is
                # exactly the kind of transition rules must react to, and
                # writing ``row.state`` here directly would leave no
                # history row, no event, and a stale dwell timestamp.
                record_state_transition(
                    session,
                    object_state=row,
                    entity=entity,
                    to_state=state,
                    actor_kind="user",
                    actor_id=self._user_id,
                )
                # Workspace-action provenance records the actual actor; a
                # stale operation-run pointer would misattribute this
                # write to a run that never made it.
                row.updated_by_operation_run_id = None
                type_counts[entity.entity_type] = type_counts.get(entity.entity_type, 0) + 1
                updated.append(
                    {
                        "entity_id": str(entity.id),
                        "canonical_name": entity.canonical_name,
                        "entity_type": entity.entity_type,
                        "state": state,
                    }
                )
        except Exception:
            # Atomic contract: a bad row must not leave earlier rows'
            # flushed state changes behind on the shared session.
            session.rollback()
            raise
        dominant_type = max(type_counts, key=lambda key: type_counts[key])
        from backend.modules.ontology.operations.object_state import (
            active_entity_type_for_entity,
        )

        dominant_entity = next(
            entity
            for entity in (session.get(Entity, uuid.UUID(item["entity_id"])) for item in updated)
            if entity is not None and entity.entity_type == dominant_type
        )
        type_row = active_entity_type_for_entity(session, dominant_entity)
        records = self._record_workspace_action(
            session,
            workspace,
            action="set_object_states",
            target_locator=_ontology_definition_locator(
                definition_kind="entity_type",
                definition_id=type_row.id if type_row else self._project_id,
                name=dominant_type,
            ),
        )
        # Counted before the commit closes the session, and reported whether
        # or not the filter form was used: a caller that has to discover
        # "is there more" by querying is a caller that will page a set its own
        # writes are shrinking.
        remaining = {
            name: _stateless_count(
                session, project_id=project.id, tenant_id=project.tenant_id, entity_type=name
            )
            for name in type_counts
        }
        session.commit()
    payload = {
        "action": "set_object_states",
        "updated": len(updated),
        "by_type": type_counts,
        "remaining_unset": remaining,
        "entities": updated[:50],
    }
    outstanding = sum(remaining.values())
    if outstanding:
        payload["note"] = (
            f"{outstanding} object(s) still have no state. Call again with the same "
            "entity_type -- do NOT paginate with OFFSET, the set shrinks as you write."
        )
    return provenance_marker(payload, records=records)


def _stateless_count(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> int:
    """How many objects of this type the agent may use still have no state row."""
    return len(
        _stateless_ids(session, project_id=project_id, tenant_id=tenant_id, entity_type=entity_type)
    )


def _stateless_ids(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> list[uuid.UUID]:
    """Stateless objects of ``entity_type`` the agent may use, in id order.

    Objects withheld from agents are neither assigned nor counted, so the
    repeat-until-zero loop the caller runs always terminates.
    """
    from sqlmodel import col, select

    from backend.models.knowledge.ontology_operations import OntologyObjectState
    from backend.modules.ontology.operations.merged_object_state import effective_state_rows

    stateless = select(col(Entity.id)).where(
        col(Entity.project_id) == project_id,
        col(Entity.entity_type) == entity_type,
        col(Entity.archived_at).is_(None),
        ~col(Entity.id).in_(select(col(OntologyObjectState.entity_id))),
    )
    if tenant_id is None:
        stateless = stateless.where(col(Entity.tenant_id).is_(None))
    else:
        stateless = stateless.where(col(Entity.tenant_id) == tenant_id)
    ids = list(session.exec(stateless.order_by(col(Entity.id))).all())
    # No row of its own is not stateless: a branch fork is in its Main
    # origin's state and a merged survivor in its member's.
    stated = effective_state_rows(
        session, project_id=project_id, tenant_id=tenant_id, entity_ids=ids
    )
    withheld = agent_hidden_ids(session, project_id, AssetKind.ENTITY, ids)
    return [entity_id for entity_id in ids if entity_id not in withheld and entity_id not in stated]


def _optional_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------
# Resolution contracts


def _stateless_assignments(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    state: Any = None,
) -> list[dict[str, str]]:
    """Every stateless object of ``entity_type``, bound to a target state.

    ``state`` defaults to the type's declared ``initial_state``. A type that
    declares no state machine yields nothing rather than guessing: putting an
    object into a state its type never declared is worse than leaving it
    stateless, and the downstream validator would reject it anyway.

    Capped at the same 500 the explicit form is capped at, so one call cannot
    quietly become an unbounded write. The caller repeats until
    ``remaining_unset`` reaches zero.
    """
    from backend.modules.ontology.entity_types.crud import get_type_definition_by_name

    definition = get_type_definition_by_name(
        session, tenant_id=tenant_id, project_id=project_id, name=entity_type
    )
    if definition is None:
        raise ValueError(f"entity type {entity_type!r} is not defined in this project")
    config = definition.operational_config or {}
    target = str(state).strip() if isinstance(state, str) and state.strip() else None
    if target is None:
        target = str(config.get("initial_state") or "").strip() or None
    if target is None:
        raise ValueError(
            f"entity type {entity_type!r} declares no initial_state; pass an explicit "
            "state, or declare the type's state machine first"
        )

    ids = _stateless_ids(
        session, project_id=project_id, tenant_id=tenant_id, entity_type=entity_type
    )[:500]
    return [{"entity_id": str(entity_id), "state": target} for entity_id in ids]
