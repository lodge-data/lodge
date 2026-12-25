"""Each run checks again that the people it acts for may read the target project.

The mapping's approver was checked when the mapping was saved. When the approver,
or the person who starts a run, can no longer read the owner project, the run
matches nothing there and reports its rows as unresolved with a value-free
reason. An agent saving a mapping is checked through its credential, so an API
key limited to some projects cannot target another.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.ontology_workspace.tabular_controls import create_table_mapping
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    materialize_tabular_ontology_mapping,
)
from backend.tests.integration.tabular.test_cross_project_tabular_targets import (
    _approve,
    _entities,
    _player_config,
)
from backend.tests.support.project_read_world import add_member, add_role, add_user

pytestmark = pytest.mark.integration
pytest_plugins = ("backend.tests.integration.tabular.test_cross_project_tabular_targets",)


def _grant(session: Session, project: Project, person: uuid.UUID, capabilities: list[str]):
    role = uuid.uuid4()
    connection = session.connection()
    add_role(
        connection, role, project.tenant_id, scope="project", capabilities=capabilities, reads=True
    )
    add_member(connection, project.id, person, role, project.tenant_id)
    session.commit()


def _person(session: Session, project: Project) -> uuid.UUID:
    """A person who maintains the linking project and holds no role in the owner."""

    person = uuid.uuid4()
    add_user(session.connection(), person, project.tenant_id)
    _grant(
        session,
        project,
        person,
        ["project.read", "ontology.data.read", "ontology.data.write", "ontology.schema.write"],
    )
    return person


def _grant_owner_read(session: Session, owner: Project, person: uuid.UUID) -> None:
    _grant(session, owner, person, ["project.read", "ontology.data.read"])


def _approved_by(session: Session, mapping: TabularOntologyMapping, person: uuid.UUID) -> None:
    session.execute(
        TabularOntologyMapping.__table__.update()
        .where(col(TabularOntologyMapping.id) == mapping.id)
        .values(approved_by=person)
    )
    session.commit()
    session.expire_all()


def _samples(session: Session, project: Project) -> list[dict]:
    stage = (
        session.scalars(
            select(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.project_id) == project.id)
            .order_by(col(OntologyProjectionRun.started_at).desc())
            .limit(1)
        )
        .one()
        .stage_statuses["deterministic_relationship_projection"]
    )
    return stage["details"]["unresolved_target_samples"]


def _links(session: Session) -> set[tuple[uuid.UUID, uuid.UUID]]:
    return {
        (edge.from_entity_id, edge.to_entity_id)
        for edge in session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "plays_for"
            )
        )
    }


@pytest.mark.parametrize("who", ["approver", "starter"])
def test_a_person_who_lost_the_owner_project_gets_no_matches_and_no_values(
    db_session: Session, project: Project, league, who: str
) -> None:
    owner, _teams, players, team_mapping = league
    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))
    person = _person(db_session, project)
    starter = project.owner_id
    if who == "approver":
        _approved_by(db_session, mapping, person)
    else:
        starter = person

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=db_session.get(TabularOntologyMapping, mapping.id),
        datatable=players,
        tenant_id=project.tenant_id,
        actor_id=starter,
    )

    assert run.status == "completed", run.failures
    # Badgers and Gophers exist in the owner, yet nothing links to them, and the
    # report names neither them nor the missing team.
    assert _links(db_session) == set()
    assert run.unresolved_target_count == 3
    assert _samples(db_session, project) == [
        {"relationship_type": "plays_for", "reason": "target project not readable"}
    ]


def test_a_person_who_reads_the_owner_project_links_as_before(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))
    person = _person(db_session, project)
    _grant_owner_read(db_session, owner, person)
    _approved_by(db_session, mapping, person)

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=db_session.get(TabularOntologyMapping, mapping.id),
        datatable=players,
        tenant_id=project.tenant_id,
        actor_id=person,
    )

    assert run.status == "completed", run.failures
    people, teams = _entities(db_session, project), _entities(db_session, owner)
    assert _links(db_session) == {
        (people["Ana"].id, teams["Badgers"].id),
        (people["Ben"].id, teams["Gophers"].id),
    }
    assert run.unresolved_target_count == 1
    assert _samples(db_session, project) == [
        {"relationship_type": "plays_for", "reason": "target not resolved"}
    ]


def test_an_agent_saving_a_mapping_is_held_to_its_credentials_project_list(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    tool_input = {
        "datatable_id": str(players.id),
        "mapping_config": _player_config(players, owner, team_mapping),
    }
    limited = AuthUser(
        user_id=str(project.owner_id),
        email="limited@test.local",
        display_name="Limited key",
        is_admin=True,
        granted_project_ids=[project.id],
    )

    # The person is an administrator; the key they act with does not reach the owner.
    with pytest.raises(ValueError, match=f"you cannot read project {owner.id}"):
        create_table_mapping(
            db_session,
            project=project,
            actor_id=project.owner_id,
            reader=limited,
            tool_input=tool_input,
        )
    widened = limited.model_copy(update={"granted_project_ids": [project.id, owner.id]})
    payload = create_table_mapping(
        db_session,
        project=project,
        actor_id=project.owner_id,
        reader=widened,
        tool_input=tool_input,
    )
    assert payload["mapping_id"]
