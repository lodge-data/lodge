"""What the project noticed on its own, placed on the map.

An alert here is one ``OperationalRuleFiring`` joined to the
``OntologyOperationRun`` it produced. That pair is the only durable record of
"the system noticed, and either acted or could not", and it is worth saying why
this is built on it rather than on anything new: the rule engine already fires
on ``state_entered | state_dwell | property_changed | operation_outcome |
schedule`` and already writes a firing row per occurrence. None of that touches
a coordinate. Joining to ``entity_geo_positions`` is one hop, and the feature
needs no new write path, no new worker and no second definition of "something
is wrong".

``modules/alerting`` is a different plane entirely and is deliberately not used:
it is operator-facing oncall notification keyed on a task name, addressed to
whoever is carrying the pager. This is addressed to the analyst looking at the
map and is keyed on an OBJECT. The two share three words -- ``info``,
``warning``, ``critical`` -- and nothing else, and sharing the vocabulary is
worth it so "critical" means one thing across the product.

NO SHAPE PARAMETER, DELIBERATELY. There is no bbox, no polygon and no viewport
here, and that is a decision rather than an omission. ``api/network/geo``'s
module docstring sets out why a caller-chosen shape is dangerous on this data:
anything observable that varies with the shape is one bit about where a
withheld facility is, and a shape can be redrawn as tightly as the caller
likes. Alerts are low-cardinality -- a project has tens of them, not millions
-- and they are read as a LIST that a map happens to also draw. A bbox would
reintroduce the redrawable probe for no product gain whatsoever.

FIRINGS ON UNPLACED ENTITIES ARE NEVER DROPPED. A firing whose entity has no
coordinate is the case where an alerting surface is most tempted to lie: the
row simply does not appear, the map looks calm, and nobody learns that the
system noticed something it could not show. Those rows come back in
``off_map`` with the reason they could not be drawn, and the pane surfaces them
as a count an operator can open. There is deliberately NO withheld reason and
no withheld count: unlike a missing placement, a count of alerts on entities
the caller may not see is a fact about hidden facilities. Row-level security
removes those entities, and a public read also subtracts entities whose
``embed`` requirement the viewer does not meet, before any figure in this
response is taken rather than reporting them as a hole.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Mapping

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.geo_temporal_contract import require_geo_replay_window
from backend.core.auth.base import AuthUser
from backend.core.network.projections.geo_sql import (
    bound_types_cte,
    visible_placements_cte,
)
from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.state_scope import object_state_scope_sql
from backend.modules.ontology.rules.firing_scope import (
    operation_run_join_sql,
    rule_firing_scope_sql,
)
from backend.modules.ontology.rules.severity import (
    effective_severity,
    severity_rank_sql,
)
from backend.modules.permissions.data_access.public_embed import public_embed_hidden
from backend.modules.permissions.disclosure import is_public_disclosure

router = APIRouter()

#: How many alerts one response may carry.
#:
#: Two orders of magnitude below the placement and state caps, and that
#: difference is the point rather than an oversight. Those surfaces answer
#: "colour everything I am drawing" and their cap tracks the draw budget. This
#: one answers "what is asking for my attention", and a list of more than a few
#: hundred is not a list a person reads -- it is a backlog, and the honest
#: response to a backlog is to say how big it is, which ``total`` does.
GEO_ALERT_CAP = 500

#: Reasons an alert exists but cannot be drawn. Closed set.
#:
#: ``unplaceable`` means the entity HAS a placement row and it is not
#: ``placed``: the binding named a property that is absent, unparseable or out
#: of range, and the per-type placement report can name the fix. ``no_placement``
#: means there is no visible placement row at all -- the type declares no geo
#: binding in this scope, or nothing has ever resolved one -- and it also covers
#: a firing with no entity at all, which is what a project-level scheduled rule
#: produces.
OFF_MAP_NO_PLACEMENT = "no_placement"
OFF_MAP_UNPLACEABLE = "unplaceable"


def _window_predicate(windowed: bool) -> str:
    return "AND firing.created_at >= :start AND firing.created_at <= :end" if windowed else ""


def _firing_entity_ids_sql(*, windowed: bool) -> str:
    """The visible entities with a firing in scope, for the public embed check."""

    return f"""
        SELECT DISTINCT firing.entity_id
          FROM operational_rule_firings firing
          JOIN operational_rules rule
            ON rule.id = firing.rule_id
           AND rule.project_id = :project_id
           AND rule.archived_at IS NULL
          JOIN entities entity
            ON entity.id = firing.entity_id
           AND entity.project_id = :project_id
           AND entity.archived_at IS NULL
         WHERE {rule_firing_scope_sql("firing")}
           {_window_predicate(windowed)}
    """


def _alerts_sql(*, windowed: bool = False) -> str:
    """Visible firings with their rule, their run, and where the object is.

    The query runs on the caller's governed session, so an entity the caller
    cannot read joins as NULL and its firing is dropped by the
    ``entity.id IS NOT NULL`` test; ``:withheld_ids`` subtracts the entities a
    public read withholds. Both happen before ``matched_count`` is taken, so
    ``total`` never counts a facility the caller may not know exists.

    THREE TABLES, THREE DIFFERENT BRANCH CONTRACTS, and every one of them is
    delegated rather than re-derived here:

    - ``operational_rule_firings`` is an overlay table and needs the anti-join
      shadow (``rules/firing_scope``), or a branch draws Main's alert twice.
    - ``ontology_operation_runs`` is EXACTLY scoped, so an ORM join would drop
      every Main firing's run inside a branch (same module).
    - ``entity_geo_positions`` needs the shared ``DISTINCT ON`` overlay plus
      the bound-types join (``projections/geo_sql``), so this surface and the
      map agree about which facilities are placeable at all.

    ``ontology_object_states`` carries the object's CURRENT state, which is not
    decoration: it is what lets the detail panel filter the available
    operations down to the ones whose ``allowed_source_states`` admit this
    object -- that filter is the answer to "what would resolve this".

    Every join to the entity is LEFT. A firing with no entity is what a
    project-level scheduled rule writes, and an inner join would delete it
    silently; the run join is LEFT for a sharper reason still, since a firing
    that FAILED before it could create a run is the single most important row
    this surface carries.

    The rule and the entity are each re-checked against ``:project_id`` even
    though the firing they hang off is already scoped to it. That is redundant
    by construction and kept anyway: the join is LEFT, so a row that failed the
    check would come back as a NULL entity rather than as an error, and the
    ``entity.id IS NOT NULL`` test below turns it into an absent row instead of
    a cross-project name in a response.
    """

    rank = severity_rank_sql(
        declared="rule.severity",
        firing_status="firing.status",
        run_status="run.status",
    )
    return f"""
    WITH{
        bound_types_cte(
            branch_predicate=branch_overlay_predicate_sql(
                "definition", table="entity_type_definitions", resource_kind="entity_type"
            )
        )
    },
    {
        visible_placements_cte(
            columns=("lon", "lat"),
            branch_predicate=branch_overlay_predicate_sql("geo", table="entity_geo_positions"),
            bound_types_only=True,
        )
    }
        SELECT firing.id AS id,
               firing.status AS status,
               firing.error AS error,
               firing.created_at AS created_at,
               firing.entity_id AS entity_id,
               firing.operation_run_id AS operation_run_id,
               rule.id AS rule_id,
               rule.name AS rule_name,
               rule.trigger_kind AS trigger_kind,
               rule.severity AS declared_severity,
               run.status AS run_status,
               run.error AS run_error,
               entity.entity_type AS entity_type,
               entity.canonical_name AS entity_name,
               object_state.state AS object_state,
               placement.entity_id AS placement_entity_id,
               placement.lon AS lon,
               placement.lat AS lat,
               {rank} AS severity_rank,
               COUNT(*) OVER () AS matched_count
          FROM operational_rule_firings firing
          JOIN operational_rules rule
            ON rule.id = firing.rule_id
           AND rule.project_id = :project_id
           AND rule.archived_at IS NULL
          LEFT JOIN entities entity
            ON entity.id = firing.entity_id
           AND entity.project_id = :project_id
           AND entity.archived_at IS NULL{
        operation_run_join_sql(run_alias="run", firing_alias="firing")
    }
          LEFT JOIN visible_placements placement
            ON placement.entity_id = firing.entity_id
          LEFT JOIN ontology_object_states object_state
            ON object_state.entity_id = firing.entity_id
           AND {object_state_scope_sql("object_state")}
         WHERE {rule_firing_scope_sql("firing")}
           AND (firing.entity_id IS NULL OR entity.id IS NOT NULL)
           AND (firing.entity_id IS NULL
                OR NOT (firing.entity_id = ANY(CAST(:withheld_ids AS uuid[]))))
           {_window_predicate(windowed)}
         ORDER BY severity_rank DESC, created_at DESC, id DESC
         LIMIT :limit
    """


def _off_map_reason(row: Mapping[str, Any]) -> str | None:
    """Why this alert cannot be drawn, or None when it can.

    The three cases are separated by the DATABASE's own invariant rather than
    by a status column this query does not select.
    ``ck_entity_geo_position_coords`` requires ``lon`` and ``lat`` to be
    non-null on exactly the ``placed`` rows and null on every other status, so
    a visible placement row with a null ordinate is precisely an unplaceable
    one. No placement row at all is a different claim -- the type declares no
    binding here, or nothing has resolved one -- and it must not be reported as
    a broken property.
    """

    if row["placement_entity_id"] is None:
        return OFF_MAP_NO_PLACEMENT
    if row["lon"] is None or row["lat"] is None:
        return OFF_MAP_UNPLACEABLE
    return None


def _alert_payload(row: Mapping[str, Any]) -> dict[str, Any]:
    """One alert, with the severity this firing actually earned.

    ``severity`` is computed here rather than read from the ``severity_rank``
    the query ordered by, so the response carries the value
    ``rules/severity.effective_severity`` produces and there is exactly one
    definition of the escalation in flight. The SQL rank exists only so the cap
    keeps the rows that matter; a test walks the whole cross product of
    (declared, firing status, run status) and asserts the two agree.
    """

    return {
        "id": str(row["id"]),
        "rule_id": str(row["rule_id"]),
        "rule_name": row["rule_name"],
        "trigger_kind": row["trigger_kind"],
        "severity": effective_severity(
            declared=row["declared_severity"],
            firing_status=row["status"],
            run_status=row["run_status"],
        ),
        "status": row["status"],
        "error": row["error"],
        "entity_id": str(row["entity_id"]) if row["entity_id"] else None,
        "entity_type": row["entity_type"],
        "entity_name": row["entity_name"],
        "state": row["object_state"],
        "operation_run_id": (str(row["operation_run_id"]) if row["operation_run_id"] else None),
        "run_status": row["run_status"],
        "run_error": row["run_error"],
        "created_at": (row["created_at"].isoformat() if row["created_at"] is not None else None),
    }


@router.get("/geo/alerts")
def get_geo_alerts(
    project_id: uuid.UUID = Query(...),
    start: datetime | None = Query(default=None),
    end: datetime | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Every rule firing in the project that a person should look at.

    A plain ``def``: every statement below is blocking Postgres I/O, so FastAPI
    runs it on a worker thread rather than parking the event loop.

    ``total`` counts the alerts this caller may see, alerts drawn on the map
    and alerts off it alike, and it is EXACT whenever ``truncated`` is false.
    When ``truncated`` is true the list was cut at ``GEO_ALERT_CAP`` and
    ``total`` still counts every alert the caller may see.
    """

    if (start is None) != (end is None):
        raise HTTPException(status_code=422, detail="start and end must be supplied together")
    if start is not None and end is not None:
        require_geo_replay_window(start, end)

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

        params: dict[str, Any] = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            # One past the cap, so "there are more" is observed rather than
            # inferred from a full page.
            "limit": GEO_ALERT_CAP + 1,
            **branch_scope_sql_params(),
        }
        if start is not None and end is not None:
            params.update({"start": start, "end": end})
        windowed = start is not None
        withheld: set[uuid.UUID] = set()
        if is_public_disclosure():
            firing_entities = session.execute(
                text(_firing_entity_ids_sql(windowed=windowed)), params
            ).scalars()
            withheld = public_embed_hidden(session, project.id, AssetKind.ENTITY, firing_entities)
        params["withheld_ids"] = sorted(withheld)
        rows = [
            dict(row)
            for row in session.execute(text(_alerts_sql(windowed=windowed)), params).mappings()
        ]
        # The window function counts the whole admitted population, though only
        # a page was fetched.
        total = int(rows[0]["matched_count"]) if rows else 0
        truncated = total > GEO_ALERT_CAP
        merged = rows[:GEO_ALERT_CAP]

        alerts: list[dict[str, Any]] = []
        off_map: list[dict[str, Any]] = []
        for row in merged:
            payload = _alert_payload(row)
            reason = _off_map_reason(row)
            if reason is None:
                payload["longitude"] = float(row["lon"])
                payload["latitude"] = float(row["lat"])
                alerts.append(payload)
            else:
                payload["reason"] = reason
                off_map.append(payload)

        return {
            "alerts": alerts,
            "off_map": off_map,
            "total": total,
            "truncated": truncated,
            "cap": GEO_ALERT_CAP,
        }


__all__ = ["GEO_ALERT_CAP", "OFF_MAP_NO_PLACEMENT", "OFF_MAP_UNPLACEABLE", "router"]
