"""Bounded operational-state history for geographic replay.

The live state row answers what is true now. Replay needs the append-only
transition table instead: one baseline at the left edge of the selected window
plus every transition through its right edge. The client can then move a
playhead without turning animation frames into API calls.

IDs, never a viewport. The caller may ask only about entity IDs it already has
from an access-filtered map artifact. Entities the caller may not read (or, on
a public read, may not see released) are removed before transitions are
counted, so neither the response nor an over-budget error reveals activity for
a withheld object.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Mapping

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.geo_object_states import GEO_STATE_MAX_ENTITIES
from backend.api.network.geo_temporal_contract import (
    GEO_REPLAY_MAX_WINDOW,
    require_geo_replay_window,
)
from backend.api.ontology.entity_ref_reads import resolve_selected_ids
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    branch_scope_sql_params,
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import owned_by_clause, scope_owned_sql
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.dwell import dwell_thresholds_for_state
from backend.modules.ontology.operations.object_state import (
    initial_state_for_type,
    state_pills_from_config,
)
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.operations.state_scope import object_state_scope_sql
from backend.modules.ontology.route_planning.state_effects import (
    planned_stop_state_effects,
)
from backend.modules.permissions.data_access.record_admission import (
    hidden_ids,
    withheld_fields,
)

router = APIRouter()

GEO_STATE_HISTORY_MAX_WINDOW = GEO_REPLAY_MAX_WINDOW
GEO_STATE_HISTORY_EVENT_CAP = 100_000


class ObjectStateHistoryRequest(BaseModel):
    project_id: uuid.UUID
    entity_ids: list[uuid.UUID] = Field(max_length=GEO_STATE_MAX_ENTITIES)
    start: datetime
    end: datetime


def _branch_predicate(alias: str) -> str:
    return scope_owned_sql(
        alias, param="current_project_branch_id", table="ontology_object_state_transitions"
    )


def _baseline_sql() -> str:
    return f"""
        SELECT DISTINCT ON (transition.entity_id)
               transition.entity_id AS entity_id,
               transition.entity_type AS entity_type,
               transition.to_state AS state,
               transition.entered_at AS entered_at
          FROM ontology_object_state_transitions transition
         WHERE transition.project_id = :project_id
           AND transition.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND {_branch_predicate("transition")}
           AND transition.entity_id = ANY(:entity_ids)
           AND transition.entered_at <= :start
         ORDER BY transition.entity_id,
                  transition.entered_at DESC,
                  transition.id DESC
    """


def _window_sql() -> str:
    return f"""
        SELECT transition.id AS id,
               transition.entity_id AS entity_id,
               transition.entity_type AS entity_type,
               transition.from_state AS from_state,
               transition.to_state AS to_state,
               transition.entered_at AS entered_at,
               transition.actor_kind AS actor_kind,
               transition.operation_run_id AS operation_run_id
          FROM ontology_object_state_transitions transition
         WHERE transition.project_id = :project_id
           AND transition.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND {_branch_predicate("transition")}
           AND transition.entity_id = ANY(:entity_ids)
           AND transition.entered_at > :start
           AND transition.entered_at <= :end
         ORDER BY transition.entered_at, transition.id
         LIMIT :event_limit
    """


def _legacy_state_sql() -> str:
    """Current rows that may fill gaps left by pre-history state writes.

    Migration 0422 could reconstruct ``state_entered_at`` for pre-history
    state rows but could not invent transition records. Rows entered before the
    replay window are truthful baselines. Rows entered inside it become a
    synthetic transition, so replay does not either hide the current state or
    incorrectly claim it existed at the left edge.
    """

    return f"""
        SELECT state.entity_id AS entity_id,
               state.entity_type AS entity_type,
               state.state AS state,
               state.state_entered_at AS entered_at
          FROM ontology_object_states state
         WHERE {object_state_scope_sql("state")}
           AND state.entity_id = ANY(:entity_ids)
           AND state.state_entered_at <= :end
    """


def _catalog(
    *,
    entity_types: set[str],
    observed_states: set[tuple[str, str]],
    definitions: Mapping[str, EntityTypeDefinition],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entity_type in sorted(entity_types):
        definition = definitions.get(entity_type)
        config = definition.operational_config if definition else None
        declared = state_pills_from_config(config)
        declared_by_name = {str(pill["name"]): pill for pill in declared}
        names = [str(pill["name"]) for pill in declared]
        names.extend(
            sorted(
                state
                for a_type, state in observed_states
                if a_type == entity_type and state not in declared_by_name
            )
        )
        for palette_index, state_name in enumerate(names):
            pill = declared_by_name.get(state_name)
            rows.append(
                {
                    "entity_type": entity_type,
                    "state": state_name,
                    "display_name": (
                        str(pill.get("display_name") or state_name) if pill else state_name
                    ),
                    "color": pill.get("color") if pill else None,
                    "palette_index": palette_index,
                    "undeclared": pill is None,
                    "dwell_thresholds": dict(dwell_thresholds_for_state(config, state_name)),
                }
            )
    return rows


@router.post("/geo/object-state-history")
def post_geo_object_state_history(
    body: ObjectStateHistoryRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return a complete, access-filtered state history for one map window."""

    require_geo_replay_window(body.start, body.end)
    requested = list(dict.fromkeys(body.entity_ids))
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")

        if not requested:
            return {
                "entity_ids": [],
                "histories": {},
                "catalog": [],
                "start": body.start,
                "end": body.end,
                "event_cap": GEO_STATE_HISTORY_EVENT_CAP,
            }

        # One resolver call: a merged-away id reads as its survivor, and a deleted or
        # unreadable id matches no row.
        requested = resolve_selected_ids(
            session, project_id=project.id, tenant_id=project.tenant_id, entity_ids=requested
        )
        candidates = list(
            session.exec(
                select(Entity.id, Entity.entity_type).where(
                    col(Entity.id).in_(requested),
                    Entity.project_id == project.id,
                    col(Entity.archived_at).is_(None),
                )
            ).all()
        )
        denied = hidden_ids(session, project.id, AssetKind.ENTITY, [row[0] for row in candidates])
        visible = {row[0]: row[1] for row in candidates if row[0] not in denied}
        visible_ids = sorted(visible, key=str)
        withheld_states = withheld_record_ids(session, AssetKind.ENTITY, visible_ids)

        params: dict[str, Any] = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "entity_ids": [
                entity_id for entity_id in visible_ids if entity_id not in withheld_states
            ],
            "start": body.start,
            "end": body.end,
            "event_limit": GEO_STATE_HISTORY_EVENT_CAP + 1,
            **branch_scope_sql_params(),
        }
        baseline_rows = [
            dict(row) for row in session.execute(text(_baseline_sql()), params).mappings()
        ]
        baseline_by_entity = {row["entity_id"]: row for row in baseline_rows}
        legacy_rows = [
            dict(row) for row in session.execute(text(_legacy_state_sql()), params).mappings()
        ]
        for row in legacy_rows:
            if row["entered_at"] <= body.start:
                baseline_by_entity.setdefault(row["entity_id"], row)

        transition_rows = [
            dict(row) for row in session.execute(text(_window_sql()), params).mappings()
        ]
        if len(transition_rows) > GEO_STATE_HISTORY_EVENT_CAP:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "state-history window contains more than "
                    f"{GEO_STATE_HISTORY_EVENT_CAP} transitions; narrow the "
                    "time window or viewport"
                ),
            )

        histories: dict[str, dict[str, Any]] = {}
        observed_states: set[tuple[str, str]] = set()
        for entity_id, entity_type in visible.items():
            if entity_id in withheld_states:
                continue
            baseline = baseline_by_entity.get(entity_id)
            histories[str(entity_id)] = {
                "entity_type": entity_type,
                "state_visibility": "accessible",
                "baseline": (
                    {
                        "state": baseline["state"],
                        "entered_at": baseline["entered_at"].isoformat(),
                    }
                    if baseline
                    else None
                ),
                "transitions": [],
            }
            if baseline:
                observed_states.add((entity_type, baseline["state"]))

        for row in transition_rows:
            history_key = str(row["entity_id"])
            history = histories.get(history_key)
            if history is None:
                continue
            history["transitions"].append(
                {
                    "id": str(row["id"]),
                    "from_state": row["from_state"],
                    "to_state": row["to_state"],
                    "entered_at": row["entered_at"].isoformat(),
                    "actor_kind": row["actor_kind"],
                    "operation_run_id": (
                        str(row["operation_run_id"]) if row["operation_run_id"] else None
                    ),
                }
            )
            observed_states.add((history["entity_type"], row["to_state"]))

        planned_effect_count = 0
        planned_resources = session.exec(
            select(Entity).where(
                col(Entity.id).in_(requested),
                Entity.project_id == project.id,
                col(Entity.tenant_id) == project.tenant_id,
                col(Entity.archived_at).is_(None),
                owned_by_clause(Entity, current_project_branch_id()),
                text("entities.properties::jsonb ? 'planned_route'"),
            )
        ).all()
        planned_ids = [resource.id for resource in planned_resources]
        planned_resource_denied = hidden_ids(session, project.id, AssetKind.ENTITY, planned_ids)
        planned_route_withheld = withheld_fields(
            session, project.id, AssetKind.ENTITY, planned_ids, "read"
        )
        visible_id_set = set(visible)
        for resource in planned_resources:
            if resource.id in planned_resource_denied or "planned_route" in (
                planned_route_withheld.get(resource.id, frozenset())
            ):
                continue
            effects = planned_stop_state_effects(
                (resource.properties or {}).get("planned_route"),
                visible_entity_ids=visible_id_set,
                start=body.start,
                end=body.end,
            )
            for effect in effects:
                history = histories.get(str(effect.entity_id))
                if history is None:
                    continue
                history["transitions"].append(
                    {
                        "id": f"planned:{effect.plan_id}:{effect.entity_id}",
                        "from_state": None,
                        "to_state": effect.state,
                        "entered_at": effect.entered_at.isoformat(),
                        "actor_kind": "operation",
                        "operation_run_id": effect.plan_id,
                        "provenance": "planned",
                    }
                )
                observed_states.add((history["entity_type"], effect.state))
                planned_effect_count += 1

        latest_transition_by_entity = {
            row["entity_id"]: row["entered_at"] for row in transition_rows
        }
        synthetic_count = 0
        for row in legacy_rows:
            history_key = str(row["entity_id"])
            history = histories.get(history_key)
            latest_transition_at = latest_transition_by_entity.get(row["entity_id"])
            if (
                history is None
                or row["entered_at"] <= body.start
                or (latest_transition_at is not None and latest_transition_at >= row["entered_at"])
            ):
                continue
            history["transitions"].append(
                {
                    "id": f"legacy-current:{entity_id}",
                    "from_state": None,
                    "to_state": row["state"],
                    "entered_at": row["entered_at"].isoformat(),
                    "actor_kind": "migration",
                    "operation_run_id": None,
                }
            )
            observed_states.add((history["entity_type"], row["state"]))
            synthetic_count += 1

        if (
            len(transition_rows) + synthetic_count + planned_effect_count
            > GEO_STATE_HISTORY_EVENT_CAP
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "state-history window contains more than "
                    f"{GEO_STATE_HISTORY_EVENT_CAP} transitions; narrow the "
                    "time window or viewport"
                ),
            )
        for history in histories.values():
            history["transitions"].sort(
                key=lambda transition: (transition["entered_at"], transition["id"])
            )

        entity_types = set(visible.values())
        definitions = {
            definition.name: definition
            for definition in session.exec(
                select(EntityTypeDefinition).where(
                    EntityTypeDefinition.project_id == project.id,
                    col(EntityTypeDefinition.name).in_(entity_types or {""}),
                )
            ).all()
        }
        # A missing current-state row does not mean an operational object has
        # no state. Every other runtime read resolves it to the type's declared
        # initial state (``current_state_for_entity``); replay must use the same
        # rule or legacy objects turn gray only on the map. The entry instant is
        # intentionally null: there is no transition from which to claim dwell
        # time, so the client colors the state but does not invent a timeline
        # event or an age band.
        for entity_id, entity_type in visible.items():
            if entity_id in withheld_states:
                histories[str(entity_id)] = {
                    "entity_type": entity_type,
                    "state_visibility": "withheld",
                    "baseline": None,
                    "transitions": [],
                }
                continue
            history = histories[str(entity_id)]
            if history["baseline"] is not None or history["transitions"]:
                continue
            definition = definitions.get(entity_type)
            if not definition or not (definition.operational_config or {}).get("enabled"):
                continue
            initial_state = initial_state_for_type(definition)
            history["baseline"] = {"state": initial_state, "entered_at": None}
            observed_states.add((entity_type, initial_state))
        catalog = _catalog(
            entity_types=entity_types,
            observed_states=observed_states,
            definitions=definitions,
        )

        return {
            "entity_ids": [str(entity_id) for entity_id in visible_ids],
            "histories": histories,
            "catalog": catalog,
            "start": body.start,
            "end": body.end,
            "event_cap": GEO_STATE_HISTORY_EVENT_CAP,
        }


__all__ = [
    "GEO_STATE_HISTORY_EVENT_CAP",
    "GEO_STATE_HISTORY_MAX_WINDOW",
    "ObjectStateHistoryRequest",
    "router",
]
