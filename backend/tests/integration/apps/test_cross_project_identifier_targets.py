"""A relationship may find its targets by identifier in another project of the tenant.

The broadcast case: staff listings in one project link to basketball teams another
project owns, joined by a team identifier rather than by one of that project's
mappings. The cross-project rules of target mappings apply unchanged: the
relationship type declares the owner project, the writer must read it, each run
checks again for the people it acts for, and unresolved targets are reported
by count and reason only.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.ontology_workspace.tabular_controls import create_table_mapping
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)
from backend.tests.integration.access.test_cross_project_tabular_target_access import (
    _approved_by,
    _grant_owner_read,
    _person,
    _samples,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    MappingValidationError,
    _columns,
    _datatable,
    _patch_rows,
    _seed_ontology,
    schema_fingerprint,
)
from backend.tests.integration.tabular.test_tabular_identifier_relationship_targets import (
    NAMESPACE,
    add_claimed_team,
    add_namespace,
    approve,
    run,
    team_config,
)
from backend.tests.support.cross_project_world import add_project

pytestmark = pytest.mark.integration


def staff_config(table, owner: Project, **extra: Any) -> dict[str, Any]:
    return {
        "entity_type": "staff_member",
        "display_name": "Staff listing",
        "identity_columns": ["staff_id"],
        "name_column": "staff_name",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "works_for",
                "source_columns": ["team_ref"],
                "target_entity_type": "team",
                "target_identifier_namespace": NAMESPACE,
                "target_project_id": str(owner.id),
                **extra,
            }
        ],
        "schema_fingerprint": schema_fingerprint(table),
    }


@pytest.fixture
def broadcast(db_session: Session, project: Project, admin_user, monkeypatch):
    """The owner holds teams with analytics ids; ``project`` lists staff naming them."""

    owner = add_project(db_session, admin_user.id, "League owner")
    db_session.commit()
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=owner.id, entity_types=["team"]
    )
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["staff_member"],
        relationship_types=[("works_for", "staff_member", "team")],
    )
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(to_type_project_id=owner.id)
    )
    db_session.commit()
    namespace = add_namespace(db_session, project)
    teams = _datatable(
        db_session,
        owner,
        name="Teams",
        columns=_columns("team_key", "team_name", "hoops_id"),
        pk_columns=["team_key"],
        row_count=2,
    )
    staff = _datatable(
        db_session,
        project,
        name="Staff listing",
        columns=_columns("staff_id", "staff_name", "team_ref"),
        pk_columns=["staff_id"],
        row_count=4,
    )
    _patch_rows(
        monkeypatch,
        {
            teams.id: [
                {"team_key": "wis", "team_name": "Badgers", "hoops_id": "100"},
                {"team_key": "min", "team_name": "Gophers", "hoops_id": "200"},
            ],
            staff.id: [
                {"staff_id": "s1", "staff_name": "Ana", "team_ref": "100"},
                {"staff_id": "s2", "staff_name": "Ben", "team_ref": "200"},
                {"staff_id": "s3", "staff_name": "Cal", "team_ref": "999"},
                {"staff_id": "s4", "staff_name": "Dee", "team_ref": "300"},
            ],
        },
    )
    team_mapping = approve(db_session, owner, teams, team_config(teams))
    assert run(db_session, owner, team_mapping, teams).status == "completed"
    add_claimed_team(db_session, owner, namespace, name="Twin A", value="300")
    add_claimed_team(db_session, owner, namespace, name="Twin B", value="300")
    return owner, staff


def links(session: Session) -> set[tuple[str, str]]:
    session.expire_all()
    names = {entity.id: entity.canonical_name for entity in session.scalars(select(Entity))}
    return {
        (names[edge.from_entity_id], names[edge.to_entity_id])
        for edge in session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "works_for"
            )
        )
    }


def test_staff_link_to_the_owners_teams_and_unresolved_ones_carry_no_values(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    mapping = approve(db_session, project, staff, staff_config(staff, owner))

    result = run(db_session, project, mapping, staff)

    assert result.status == "completed", result.failures
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers")}
    edges = list(db_session.scalars(select(EntityRelationship)))
    assert {edge.project_id for edge in edges} == {project.id}
    assert {edge.to_entity_project_id for edge in edges} == {owner.id}
    # A missing and an ambiguous value read the same: the report must not say
    # which of the owner's records exist or are duplicated.
    assert result.unresolved_target_count == 2
    assert _samples(db_session, project) == [
        {"relationship_type": "works_for", "reason": "target not resolved"}
    ]
    owner_teams = db_session.scalars(select(Entity).where(col(Entity.project_id) == owner.id))
    assert {team.canonical_name for team in owner_teams} == {
        "Badgers",
        "Gophers",
        "Twin A",
        "Twin B",
    }


def test_an_approver_who_lost_the_owner_project_matches_nothing(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    mapping = approve(db_session, project, staff, staff_config(staff, owner))
    _approved_by(db_session, mapping, _person(db_session, project))

    result = run(db_session, project, db_session.get(TabularOntologyMapping, mapping.id), staff)

    assert result.status == "completed", result.failures
    assert links(db_session) == set()
    assert result.unresolved_target_count == 4
    assert _samples(db_session, project) == [
        {"relationship_type": "works_for", "reason": "target project not readable"}
    ]


def test_an_approver_who_reads_the_owner_project_links(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    mapping = approve(db_session, project, staff, staff_config(staff, owner))
    person = _person(db_session, project)
    _grant_owner_read(db_session, owner, person)
    _approved_by(db_session, mapping, person)

    result = run(db_session, project, db_session.get(TabularOntologyMapping, mapping.id), staff)

    assert result.status == "completed", result.failures
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers")}


def test_saving_is_refused_for_a_writer_who_cannot_read_the_owner(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    person = _person(db_session, project)

    with pytest.raises(MappingValidationError, match=f"you cannot read project {owner.id}"):
        require_readable_foreign_targets(
            db_session,
            user_or_id=person,
            project_id=project.id,
            mapping_config=staff_config(staff, owner),
        )


def test_an_agent_saves_an_identifier_entry_only_with_a_credential_reaching_the_owner(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    tool_input = {"datatable_id": str(staff.id), "mapping_config": staff_config(staff, owner)}
    limited = AuthUser(
        user_id=str(project.owner_id),
        email="limited@test.local",
        display_name="Limited key",
        is_admin=True,
        granted_project_ids=[project.id],
    )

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
    stored = db_session.get(TabularOntologyMapping, payload["mapping_id"])
    assert stored is not None
    (relationship,) = stored.mapping_config["relationship_mappings"]
    assert relationship["target_identifier_namespace"] == NAMESPACE


def test_a_type_that_does_not_declare_the_owner_project_is_refused(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(to_type_project_id=None)
    )
    db_session.commit()

    with pytest.raises(MappingValidationError, match="does not declare project"):
        approve(db_session, project, staff, staff_config(staff, owner))


def test_a_namespace_the_owner_no_longer_declares_unique_is_refused(
    db_session: Session, project: Project, broadcast
) -> None:
    owner, staff = broadcast
    db_session.execute(
        TabularOntologyMapping.__table__.update()
        .where(col(TabularOntologyMapping.project_id) == owner.id)
        .values(status="retired")
    )
    db_session.execute(
        EntityResolutionContract.__table__.update()
        .where(col(EntityResolutionContract.project_id) == owner.id)
        .values(enabled=False)
    )
    db_session.commit()

    with pytest.raises(MappingValidationError, match="not declared unique"):
        approve(db_session, project, staff, staff_config(staff, owner))
