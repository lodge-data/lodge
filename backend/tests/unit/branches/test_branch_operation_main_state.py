"""A branch action sees the target's Main state until the branch moves it.

Proposing an operation forks the target entity into the branch, and the fork
has a new id. Main's state row stays keyed on the Main id, so the run used to
find no state for the fork, fall back to the type's initial state, and refuse
any action allowed only from the state Main actually holds. A record whose
Main state equals the initial state hid the bug.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.geofences import (
    GEOFENCE_STATE_ARCHIVED,
    create_geofence,
    geofence_payload,
)
from backend.modules.ontology.geo.polygon import decode_request_polygon
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.merged_object_state import (
    INHERITED_FROM_KEY,
    inherited_state_index,
)
from backend.modules.ontology.operations.object_state import (
    current_state_for_entity,
    ensure_branch_entity,
    ensure_object_state,
    record_state_transition,
)
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.unit


def _candidate_on_main_in_shortlisted(session: Session, project: Project) -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="builder_candidate",
            display_name="Builder candidate",
            stratum=STRATUM_OPERATIONAL,
            properties=[],
            operational_config={
                "enabled": True,
                "initial_state": "sourced",
                "states": [
                    {"name": "sourced", "display_name": "Sourced"},
                    {"name": "shortlisted", "display_name": "Shortlisted"},
                    {"name": "invited", "display_name": "Invited"},
                ],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="builder_candidate",
        canonical_name="Candidate One",
        properties={},
    )
    session.add(entity)
    session.flush()
    state = ensure_object_state(session, entity)
    record_state_transition(session, object_state=state, entity=entity, to_state="shortlisted")
    session.commit()
    session.refresh(entity)
    return entity


def _branch(session: Session, project: Project, admin_user) -> uuid.UUID:
    branch = create_project_branch(
        session,
        project=project,
        name=f"Invite test {uuid.uuid4().hex}",
        actor_id=admin_user.id,
    )
    session.commit()
    return branch.id


def _main_state_row(session: Session, entity: Entity) -> OntologyObjectState:
    row = session.exec(
        select(OntologyObjectState)
        .where(OntologyObjectState.entity_id == entity.id)
        .where(OntologyObjectState.project_branch_id == None)  # noqa: E711
        .execution_options(include_all_project_branches=True, populate_existing=True)
    ).one()
    return row


def test_branch_operation_runs_from_the_main_state_and_leaves_main_alone(
    db_session: Session, project: Project, admin_user
) -> None:
    entity = _candidate_on_main_in_shortlisted(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="record_invite_sent",
        display_name="Record invite sent",
        target_entity_type="builder_candidate",
        allowed_source_states=["shortlisted"],
        resulting_state="invited",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    branch_id = _branch(db_session, project, admin_user)

    with project_branch_scope(branch_id):
        run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=entity,
            parameters={},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        assert run.target_entity_id != entity.id, "the target is the branch working copy"
        assert run.status == "approved"
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        db_session.commit()

        assert run.status == "succeeded"
        branch_state = db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == run.target_entity_id)
        ).one()
        transitions = db_session.exec(
            select(OntologyObjectStateTransition).where(
                OntologyObjectStateTransition.entity_id == run.target_entity_id
            )
        ).all()

    assert branch_state.project_branch_id == branch_id
    assert branch_state.state == "invited"
    assert branch_state.previous_state == "shortlisted"
    assert INHERITED_FROM_KEY not in (branch_state.state_context or {})
    # Seeding the branch row from Main is not an entry into the initial state.
    assert [(row.from_state, row.to_state) for row in transitions] == [("shortlisted", "invited")]

    main_state = _main_state_row(db_session, entity)
    assert main_state.state == "shortlisted"
    assert main_state.previous_state == "sourced"


def test_a_forked_entity_reads_its_main_state_without_writing(
    db_session: Session, project: Project, admin_user
) -> None:
    entity = _candidate_on_main_in_shortlisted(db_session, project)
    branch_id = _branch(db_session, project, admin_user)

    with project_branch_scope(branch_id):
        main_id = entity.id
        working = ensure_branch_entity(db_session, entity)
        working_id = working.id
        db_session.commit()
        assert working_id != main_id
        state = current_state_for_entity(db_session, working)
        branch_rows = db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == working_id)
        ).all()

    assert state == "shortlisted"
    assert branch_rows == []


def _fork(session: Session, entity: Entity, branch_id: uuid.UUID) -> uuid.UUID:
    with project_branch_scope(branch_id):
        working_id = ensure_branch_entity(session, entity).id
        session.commit()
    assert working_id != entity.id
    return working_id


def test_the_project_wide_state_index_counts_a_fork_in_its_main_state(
    db_session: Session, project: Project, admin_user
) -> None:
    """Rule targeting and pipeline state filters read this index, not an id list."""
    entity = _candidate_on_main_in_shortlisted(db_session, project)
    main_id = entity.id
    branch_id = _branch(db_session, project, admin_user)
    working_id = _fork(db_session, entity, branch_id)

    with project_branch_scope(branch_id):
        index = inherited_state_index(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    on_main = inherited_state_index(db_session, project_id=project.id, tenant_id=project.tenant_id)

    assert working_id in index
    assert index[working_id].state == "shortlisted"
    assert index[working_id].entity_id == main_id
    assert on_main == {}


def test_a_forked_geofence_reports_its_main_state(
    db_session: Session, project: Project, admin_user
) -> None:
    fence = create_geofence(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Yard A",
        polygon=decode_request_polygon(
            {
                "type": "Polygon",
                "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]],
            }
        ),
        zone_kind="inclusion",
    )
    state = ensure_object_state(db_session, fence)
    record_state_transition(
        db_session, object_state=state, entity=fence, to_state=GEOFENCE_STATE_ARCHIVED
    )
    db_session.commit()
    branch_id = _branch(db_session, project, admin_user)
    working_id = _fork(db_session, fence, branch_id)

    with project_branch_scope(branch_id):
        working = db_session.get(Entity, working_id)
        assert working is not None
        payload = geofence_payload(db_session, working)

    assert payload["state"] == GEOFENCE_STATE_ARCHIVED
