"""Operational state for the entities a map is currently drawing.

A SIDECAR, deliberately, rather than more arrays on the packed window
artifact. Four independent reasons, any one of them sufficient:

1. Cache identity. The window artifact is keyed by
   ``(projection, budget, bbox, labels, color_property)`` and handed to
   whoever asks for that key next. State moves on operational tempo -- a
   truck arrives, a line goes down -- so packing it means choosing between
   invalidating every tile in the viewport grid on every transition, and
   showing stale state. Stale state on a map that also carries alerts is
   worse than no state at all.
2. State is read per caller: the packed artifact cache is shared by every
   reader, while the governed state read answers for this caller's visible
   entities only.
3. Branch shadowing. ``ontology_object_states`` needs the overlay-plus-
   anti-join in ``operations/state_scope``; the packed builders' SQL does not
   model it, and teaching them would mean teaching the artifact cache about
   branch identity.
4. ``geo_placement_signature`` already exists as the "coordinates changed,
   nothing else did" token. State needs the same separation in the other
   direction, and a sidecar IS that separation.

IDS, NEVER A BOX. The caller sends the entity ids it already holds, because
they already survived placement and access in the window it just drew. A
bbox-scoped variant would be a second positional oracle over the same
facilities -- the concern ``api/network/geo``'s module docstring spells out --
and it would buy nothing, since the caller has the ids in hand.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.geo_action_targets import anchored_action_targets
from backend.api.ontology.entity_ref_reads import resolve_selected_ids
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_sql_params
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.dwell import (
    dwell_band,
    dwell_thresholds_for_state,
)
from backend.modules.ontology.operations.hidden_target_fields import hidden_target_fields
from backend.modules.ontology.operations.object_state import (
    initial_state_for_type,
    state_pills_from_config,
)
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.operations.run_queries import operation_runs_on
from backend.modules.ontology.operations.state_scope import object_state_scope_sql
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()

# How many entities one request may ask about. Matches the pane's own node
# budget rather than being smaller: the caller is asking about entities it is
# already drawing, so a cap below the draw budget would silently leave part of
# a map uncoloured. Over the cap is a 422, never a truncation -- a map that
# quietly stops colouring some facilities reads as "those have no state".
GEO_STATE_MAX_ENTITIES = 50_000


class ObjectStateBatchRequest(BaseModel):
    """The entities whose operational state the pane wants to colour by."""

    project_id: uuid.UUID
    entity_ids: list[uuid.UUID]


def _state_rows_sql() -> str:
    """Visible state rows for a bounded id list.

    ``entity_id = ANY(:entity_ids)`` against
    ``uq_ontology_object_state_entity`` is one index probe per id, and the id
    list is capped, so this stays a bounded lookup however large the project
    grows.

    The entity join is what applies project, tenant and archive scope to the
    ENTITY rather than only to its state row -- a state row orphaned by an
    archived entity must not colour anything.
    """

    return f"""
        SELECT state.entity_id AS entity_id,
               state.entity_type AS entity_type,
               state.state AS state,
               state.previous_state AS previous_state,
               state.state_entered_at AS state_entered_at
          FROM ontology_object_states state
          JOIN entities entity ON entity.id = state.entity_id
         WHERE {object_state_scope_sql("state")}
           AND state.entity_id = ANY(:entity_ids)
           AND entity.project_id = :project_id
           AND entity.archived_at IS NULL
    """


@router.post("/geo/object-states")
def post_geo_object_states(
    body: ObjectStateBatchRequest,
    actions_only: bool = False,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Operational state, dwell band and legend for a batch of entities.

    ``actions_only`` omits state details. If no active operations are visible
    in this project scope, it proves that further action batches are unnecessary.

    A plain ``def``: every statement below is blocking Postgres I/O, so
    FastAPI runs it on a worker thread instead of parking the event loop.

    An entity the caller may not read (or, on a public read, may not see
    released) is ABSENT from ``states`` and
    subtracted from every figure in ``legend`` BEFORE the counts are taken.
    Not marked withheld, not counted separately: a count of hidden facilities
    is a fact about hidden facilities. The response an under-privileged caller
    gets is the response they would have got had they never sent the id.

    An entity with no state row is absent too, and reported only as
    ``stateless_count`` over the visible population -- which is how the pane
    can say "these are uncoloured because nothing has happened to them yet"
    rather than leaving an operator to guess.
    """

    if len(body.entity_ids) > GEO_STATE_MAX_ENTITIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"object-state batch of {len(body.entity_ids)} entities is above "
                f"the {GEO_STATE_MAX_ENTITIES} limit; narrow the viewport"
            ),
        )

    entity_ids = list(dict.fromkeys(body.entity_ids))
    if not entity_ids:
        return {
            "states": {},
            "legend": [],
            "stateless_count": 0,
            "actionable_entity_ids": [],
            "action_target_entity_ids": {},
        }

    with get_session() as session:
        authz = verify_project_capability(session, body.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        # One resolver call: a merged-away id reads as its survivor, and a deleted or
        # unreadable id matches no row.
        entity_ids = resolve_selected_ids(
            session, project_id=project.id, tenant_id=project.tenant_id, entity_ids=entity_ids
        )
        if actions_only and not _project_actions_possible(session, project, authz.capabilities):
            return {
                "actionable_entity_ids": [],
                "action_target_entity_ids": {},
                "project_actions_unavailable": True,
            }

        params: dict[str, Any] = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "entity_ids": entity_ids,
            **branch_scope_sql_params(),
        }
        rows = {
            row["entity_id"]: row
            for row in session.execute(text(_state_rows_sql()), params).mappings()
        }

        # Access is decided over the WHOLE requested batch, not only over the
        # ids that produced a state row. Deciding it per state row would make
        # "stateless" mean "no row", and then an id that returned neither a
        # state nor a stateless tick would be telling the caller: this entity
        # exists, has a state, and you may not see it. That is a bit about a
        # withheld facility.
        caller_capabilities = authz.capabilities
        denied = hidden_ids(session, project.id, AssetKind.ENTITY, entity_ids)

        # Which of the requested ids are real, visible entities of this project.
        # Id-only: the response needs no entity field at all -- the state row
        # already carries ``entity_type`` -- so pulling whole rows would drag
        # every properties blob out of Postgres to answer a set-membership
        # question.
        visible_entities = {
            row_id: entity_type
            for row_id, entity_type in session.exec(
                select(Entity.id, Entity.entity_type).where(
                    col(Entity.id).in_(entity_ids),
                    Entity.project_id == project.id,
                    col(Entity.archived_at).is_(None),
                )
            ).all()
            if row_id not in denied
        }
        visible_ids = set(visible_entities)
        withheld_states = withheld_record_ids(session, AssetKind.ENTITY, visible_ids)
        hidden_fields = hidden_target_fields(session, withheld_states)

        # Only the types actually present. The legend cannot mention a type
        # nothing in view belongs to, so loading every definition in the project
        # reads JSON blobs to discard them.
        referenced_types = set(visible_entities.values()) | {
            row["entity_type"]
            for entity_id, row in rows.items()
            if entity_id in visible_ids and row["entity_type"]
        }
        definitions_stmt = select(EntityTypeDefinition).where(
            EntityTypeDefinition.project_id == project.id,
            col(EntityTypeDefinition.name).in_(referenced_types or {""}),
        )
        definitions_stmt = tenant_filter(
            definitions_stmt,
            EntityTypeDefinition,
            project.tenant_id,
        )
        definitions = {
            definition.name: definition for definition in session.exec(definitions_stmt).all()
        }

        operations_by_type: dict[str, list[OntologyOperationTypeDefinition]] = {}
        if {
            "operation.type.read",
            "operation.run.read",
        }.issubset(caller_capabilities):
            operation_stmt = select(OntologyOperationTypeDefinition).where(
                OntologyOperationTypeDefinition.project_id == project.id,
                OntologyOperationTypeDefinition.status == "active",
                col(OntologyOperationTypeDefinition.target_entity_type).in_(
                    referenced_types or {""}
                ),
            )
            operation_stmt = tenant_filter(
                operation_stmt,
                OntologyOperationTypeDefinition,
                project.tenant_id,
            )
            for operation in session.exec(operation_stmt).all():
                operations_by_type.setdefault(operation.target_entity_type, []).append(operation)

        # ONE instant for the whole batch. Read per row, two identical objects
        # could land in different dwell bands because the clock moved between
        # them mid-response.
        now = datetime.now(timezone.utc)

        # Memoized per (type, state): the answer depends on nothing else, and
        # resolving it per entity re-walks the type's declared states list
        # 50,000 times to produce at most a few dozen distinct answers.
        threshold_cache: dict[tuple[str, str], Any] = {}

        states: dict[str, dict[str, Any]] = {}
        actionable_entity_ids: list[str] = []
        counts: dict[tuple[str, str], int] = {}
        stateless_count = 0
        for entity_id in visible_ids:
            row = rows.get(entity_id)
            entity_type = visible_entities[entity_id]
            definition = definitions.get(entity_type)
            current_state = (
                row["state"]
                if row is not None and row["state"]
                else initial_state_for_type(definition)
                if definition is not None
                else "new"
            )
            if any(
                operation_runs_on(
                    operation, definition, current_state, hidden_fields.get(entity_id, set())
                )
                for operation in operations_by_type.get(entity_type, [])
            ):
                actionable_entity_ids.append(str(entity_id))
            if entity_id in withheld_states:
                continue
            if row is None:
                stateless_count += 1
                continue
            state_name = row["state"]
            if not state_name:
                stateless_count += 1
                continue
            entity_type = row["entity_type"] or ""
            cache_key = (entity_type, state_name)
            thresholds = threshold_cache.get(cache_key)
            if thresholds is None:
                definition = definitions.get(entity_type)
                thresholds = dwell_thresholds_for_state(
                    definition.operational_config if definition else None,
                    state_name,
                )
                threshold_cache[cache_key] = thresholds
            states[str(entity_id)] = {
                "state": state_name,
                "entity_type": entity_type,
                "dwell_band": dwell_band(row["state_entered_at"], now, thresholds),
            }
            counts[cache_key] = counts.get(cache_key, 0) + 1

        action_target_entity_ids = anchored_action_targets(
            session,
            project=project,
            visible_ids=visible_ids,
            state_params=params,
            caller_capabilities=caller_capabilities,
        )
        for anchor_token in action_target_entity_ids:
            if anchor_token not in actionable_entity_ids:
                actionable_entity_ids.append(anchor_token)

        legend = _build_legend(counts, definitions)

        actions = {
            "actionable_entity_ids": actionable_entity_ids,
            "action_target_entity_ids": action_target_entity_ids,
            "withheld_entity_ids": sorted(str(entity_id) for entity_id in withheld_states),
        }
        if actions_only:
            return actions
        return {
            "states": states,
            "legend": legend,
            "stateless_count": stateless_count,
            **actions,
        }


def _build_legend(
    counts: dict[tuple[str, str], int],
    definitions: dict[str, EntityTypeDefinition],
) -> list[dict[str, Any]]:
    """Legend rows, coloured by a DECLARATION rather than by the window.

    This is the whole reason colour is resolved server-side. The existing
    ``color_property`` dictionary is window-local -- its values and counts are
    over whichever nodes this artifact happens to carry -- which is fine for an
    ad-hoc property and fatal for a state: pan the map and ``stuck`` would
    change colour.

    So a state's colour comes from its POSITION IN THE TYPE'S DECLARED STATES,
    or from an explicitly declared hex. Both are stable across viewport, zoom
    and time. ``palette_index`` travels rather than a resolved colour so the
    client passes it through its own ``paletteColorAt`` -- one palette, and a
    legend swatch that is literally the colour the canvas drew.

    ONE numbering scheme, continued WITHIN a type. An earlier version numbered
    undeclared states from ``max(palette_index) + 1`` across the whole legend,
    which reintroduced exactly the defect this function exists to prevent: rows
    are only emitted for states with a count, so a type whose highest-indexed
    state left the viewport shrank that maximum and recoloured every undeclared
    state on the map. An undeclared state now takes ``len(declared) + k`` for
    its OWN type, which depends on the declaration and on nothing else. Cross-
    type index reuse is normal and always was -- colours key on
    ``entity_type::state``.
    """

    rows: list[dict[str, Any]] = []
    for entity_type in sorted({entity_type for entity_type, _ in counts}):
        # Through the canonical reader, so a state's label here is the label
        # every other surface gives it. Two normalizers for one structure is
        # how the same object came to read ``awaiting_review`` on one surface
        # and "Awaiting Review" on the pill beside it.
        declared = state_pills_from_config(
            definitions[entity_type].operational_config if entity_type in definitions else None
        )
        index_of = {pill["name"]: index for index, pill in enumerate(declared)}
        pill_of = {pill["name"]: pill for pill in declared}
        # Where this type's undeclared states start. Past every declared one,
        # so an undeclared state can never steal a declared state's colour.
        next_index = len(declared)

        for state in sorted(name for a_type, name in counts if a_type == entity_type):
            pill = pill_of.get(state)
            index = index_of.get(state)
            undeclared = pill is None
            if undeclared:
                index = next_index
                next_index += 1
            rows.append(
                {
                    "entity_type": entity_type,
                    "state": state,
                    "display_name": (pill or {}).get("display_name") or state,
                    "color": (pill or {}).get("color"),
                    "palette_index": index,
                    "count": counts[(entity_type, state)],
                    # A state the type stopped declaring while objects were
                    # still sitting in it. Stated, because a legend that shows
                    # it silently is claiming it is part of the model.
                    "undeclared": undeclared,
                }
            )
    return rows


__all__ = ["GEO_STATE_MAX_ENTITIES", "router"]


def _project_actions_possible(
    session: Session, project: Project, caller_capabilities: frozenset[str]
) -> bool:
    """Whether this caller could discover an action anywhere in the selected project scope."""
    if not {"operation.type.read", "operation.run.read"}.issubset(caller_capabilities):
        return False
    statement = select(OntologyOperationTypeDefinition.id).where(
        OntologyOperationTypeDefinition.project_id == project.id,
        OntologyOperationTypeDefinition.status == "active",
    )
    statement = tenant_filter(statement, OntologyOperationTypeDefinition, project.tenant_id)
    return session.exec(statement.limit(1)).first() is not None
