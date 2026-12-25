"""The agent and the operator must mint the SAME fence.

Two creation paths for one object is how a fence ends up rendering but never
firing: one path forgets the state ignition, or the stratum, or the placement,
and the divergence only shows up weeks later as a rule that never ran. So these
tests assert the invariants on the object itself -- stratum, placement, state
transition -- rather than that the call returned ``ok``.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.core.agent.ontology_workspace.control_schema import (
    BRANCH_SAFE_ACTIONS,
    GEOFENCE_ACTIONS,
    GEOFENCE_MUTATION_ACTIONS,
)
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_STATUS_PLACED,
    EntityGeoPosition,
)
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.geo.geofences import (
    GEOFENCE_ENTITY_TYPE,
    GEOFENCE_STATE_ACTIVE,
    GEOFENCE_STATE_ARCHIVED,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.unit

YARD = {
    "type": "Polygon",
    "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]],
}


def _run(coro):
    return asyncio.run(coro)


def _tool(session_factory, project: Project, user: User, workspace: OntologyWorkspace):
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=user.id,
        auth_user=auth_user(user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=user.id,
        )
    )
    return tool


@pytest.fixture
def workspace(db_session: Session, project: Project, admin_user: User) -> OntologyWorkspace:
    row = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ontology Studio",
        created_by=admin_user.id,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_agent_created_fence_is_operational_placed_and_ignited(
    db_session: Session, session_factory, project: Project, admin_user: User, workspace
) -> None:
    """One call, three invariants, and each has its own way of going wrong.

    STRATUM: ``world`` would put fences in front of entity resolution, and two
    "Yard A"s at two plants are exactly the pair it merges -- one polygon where
    there were two, and every rule on either one now watching the wrong place.

    PLACEMENT: without a row in ``entity_geo_positions`` the fence is invisible
    to the region probe, so its own sweep finds nobody and it fires nothing,
    silently.

    STATE: a raw ``row.state`` write leaves ``state_entered_at`` unset and
    writes no transition row, so the fence's first moment never reaches the
    append-only log.
    """

    tool = _tool(session_factory, project, admin_user, workspace)
    result = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Yard A",
                "boundary": YARD,
                "zone_kind": "inclusion",
                "notes": "north gate",
            }
        )
    )
    assert result["ok"] is True
    fence_id = result["geofence"]["geofence_id"]

    definition = db_session.exec(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.name) == GEOFENCE_ENTITY_TYPE
        )
    ).one()
    assert definition.stratum == STRATUM_OPERATIONAL
    assert definition.geo_binding["geometry_property"] == "boundary"

    placement = db_session.exec(
        select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == fence_id)
    ).one()
    assert placement.placement_status == PLACEMENT_STATUS_PLACED
    assert (placement.min_lon, placement.min_lat) == (0.0, 0.0)
    assert (placement.max_lon, placement.max_lat) == (1.0, 1.0)

    state = db_session.exec(
        select(OntologyObjectState).where(col(OntologyObjectState.entity_id) == fence_id)
    ).one()
    assert state.state == GEOFENCE_STATE_ACTIVE
    assert state.state_entered_at is not None

    transitions = db_session.exec(
        select(OntologyObjectStateTransition).where(
            col(OntologyObjectStateTransition.entity_id) == fence_id
        )
    ).all()
    assert [(t.from_state, t.to_state) for t in transitions] == [
        (None, GEOFENCE_STATE_ACTIVE)
    ]


def test_archive_moves_state_and_takes_the_fence_off_the_map(
    db_session: Session, session_factory, project: Project, admin_user: User, workspace
) -> None:
    tool = _tool(session_factory, project, admin_user, workspace)
    created = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Yard A",
                "boundary": YARD,
                "zone_kind": "exclusion",
            }
        )
    )
    fence_id = created["geofence"]["geofence_id"]

    archived = _run(
        tool.execute({"action": "archive_geofence", "geofence_id": fence_id})
    )
    assert archived["ok"] is True
    assert archived["geofence"]["state"] == GEOFENCE_STATE_ARCHIVED
    assert archived["geofence"]["archived"] is True

    db_session.expire_all()
    transitions = db_session.exec(
        select(OntologyObjectStateTransition)
        .where(col(OntologyObjectStateTransition.entity_id) == fence_id)
        .order_by(col(OntologyObjectStateTransition.entered_at))
    ).all()
    assert [t.to_state for t in transitions] == [
        GEOFENCE_STATE_ACTIVE,
        GEOFENCE_STATE_ARCHIVED,
    ]

    # Off the map, through the same placement writer every archived entity uses.
    assert (
        db_session.exec(
            select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == fence_id)
        ).all()
        == []
    )


def test_list_excludes_archived_by_default_and_is_not_a_mutation(
    db_session: Session, session_factory, project: Project, admin_user: User, workspace
) -> None:
    """``list_geofences`` must stay a read.

    Classed as a mutation, the agent loop would demand provenance for a listing
    and the operator would be asked to approve one -- for the call an author
    makes purely to find the ``geofence_id`` a zone rule needs.
    """

    assert "list_geofences" in GEOFENCE_ACTIONS
    assert "list_geofences" not in GEOFENCE_MUTATION_ACTIONS
    assert "list_geofences" not in BRANCH_SAFE_ACTIONS

    tool = _tool(session_factory, project, admin_user, workspace)
    assert tool.mutation_kind({"action": "list_geofences"}) == "read"
    assert tool.mutation_kind({"action": "create_geofence"}) == "ontology_definition"
    assert tool.mutation_kind({"action": "archive_geofence"}) == "ontology_definition"

    kept = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Standing",
                "boundary": YARD,
                "zone_kind": "dwell",
            }
        )
    )
    retired = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Retired",
                "boundary": YARD,
                "zone_kind": "corridor",
            }
        )
    )
    _run(
        tool.execute(
            {
                "action": "archive_geofence",
                "geofence_id": retired["geofence"]["geofence_id"],
            }
        )
    )

    listed = _run(tool.execute({"action": "list_geofences"}))
    assert listed["count"] == 1
    assert [row["geofence_id"] for row in listed["geofences"]] == [
        kept["geofence"]["geofence_id"]
    ]

    with_archived = _run(
        tool.execute({"action": "list_geofences", "include_archived": True})
    )
    assert with_archived["count"] == 2


def test_a_repairable_ring_is_stored_repaired_not_as_sent(
    db_session: Session, session_factory, project: Project, admin_user: User, workspace
) -> None:
    """The fence stores what the DECODER blessed, never the caller's bytes.

    A bowtie is two mouse gestures away. ``make_valid`` splits this one into two
    triangles, so it is accepted -- and the boundary written to the entity must
    be that repaired geometry. Storing the raw ring instead would leave every
    later sweep re-deciding containment against a self-intersecting shape, where
    shapely either raises deep inside a predicate or answers wrongly and says
    nothing.
    """

    tool = _tool(session_factory, project, admin_user, workspace)
    result = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Bowtie",
                "boundary": {
                    "type": "Polygon",
                    "coordinates": [
                        [[0.0, 0.0], [1.0, 1.0], [1.0, 0.0], [0.0, 1.0], [0.0, 0.0]]
                    ],
                },
                "zone_kind": "inclusion",
            }
        )
    )
    assert result["ok"] is True

    fence = db_session.exec(
        select(Entity).where(col(Entity.id) == result["geofence"]["geofence_id"])
    ).one()
    stored = fence.properties["boundary"]
    # Repaired into a MultiPolygon of two triangles: not the Polygon that was
    # sent, which is the whole point.
    assert stored["type"] == "MultiPolygon"

    from shapely import from_geojson

    assert from_geojson(json.dumps(stored)).is_valid


def test_a_ring_that_cannot_be_repaired_is_refused(
    db_session: Session, session_factory, project: Project, admin_user: User, workspace
) -> None:
    """A zero-area ring is not a region and must not become a fence.

    ``make_valid`` degrades it to a line, which is not something anybody drew a
    zone around. Accepting it would mint a fence that can never contain
    anything and whose rules would look merely quiet.
    """

    tool = _tool(session_factory, project, admin_user, workspace)
    result = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Collapsed",
                "boundary": {
                    "type": "Polygon",
                    "coordinates": [
                        [[0.0, 0.0], [1.0, 1.0], [2.0, 2.0], [0.0, 0.0]]
                    ],
                },
                "zone_kind": "inclusion",
            }
        )
    )
    assert result["ok"] is False
    assert (
        db_session.exec(
            select(Entity).where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)
        ).all()
        == []
    )


def test_an_unknown_zone_kind_is_refused(
    session_factory, project: Project, admin_user: User, workspace
) -> None:
    tool = _tool(session_factory, project, admin_user, workspace)
    result = _run(
        tool.execute(
            {
                "action": "create_geofence",
                "name": "Nowhere",
                "boundary": YARD,
                "zone_kind": "perimeter",
            }
        )
    )
    assert result["ok"] is False
    assert "zone_kind must be one of" in result["error"]
