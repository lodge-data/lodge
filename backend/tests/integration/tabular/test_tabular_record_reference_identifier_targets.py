"""An identifier entry may read its value from the record a source cell names by id.

The staff-listing case: a table carries the id of a team record in its own
project, and that record, not the table, holds the league's team identifier as a
claim. The entry reads each record's claim and links to the one team another
project holds under it. A cell that is not a record id, names no readable record,
or a record that claims no value or several stays unresolved with that reason;
the other project's records are never named in the report.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    resolved_mapping_dependency_ids,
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
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.integration


def staff_entry(owner: Project, **extra: Any) -> dict[str, Any]:
    return {
        "relationship_type": "works_for",
        "source_columns": ["team_entity_id"],
        "target_entity_type": "team",
        "target_identifier_namespace": NAMESPACE,
        "target_project_id": str(owner.id),
        "source_record_entity_type": "team",
        **extra,
    }


def staff_config(table, owner: Project, **extra: Any) -> dict[str, Any]:
    return {
        "entity_type": "staff_member",
        "display_name": "Staff listing",
        "identity_columns": ["staff_id"],
        "name_column": "staff_name",
        "property_mappings": [],
        "relationship_mappings": [staff_entry(owner, **extra)],
        "schema_fingerprint": schema_fingerprint(table),
    }


def _claim(session: Session, team: Entity, namespace, value: str) -> None:
    session.add(
        EntityIdentifierClaim(
            tenant_id=team.tenant_id,
            project_id=team.project_id,
            entity_id=team.id,
            entity_type_name="team",
            namespace_id=namespace.id,
            namespace_name=NAMESPACE,
            raw_value=value,
            normalized_value=value,
            validation_status="valid",
        )
    )
    session.commit()


def _team(session: Session, project: Project, name: str) -> Entity:
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name=name,
    )
    session.add(team)
    session.commit()
    return team


@pytest.fixture
def listing(db_session: Session, project: Project, admin_user, monkeypatch):
    """The owner holds league teams; ``project`` (BB) holds its own teams and staff."""

    owner = add_project(db_session, admin_user.id, "League owner")
    db_session.commit()
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=owner.id, entity_types=["team"]
    )
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["staff_member", "team"],
        relationship_types=[("works_for", "staff_member", "team")],
    )
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(to_type_project_id=owner.id)
    )
    db_session.commit()
    namespace = add_namespace(db_session, project)
    league_teams = _datatable(
        db_session,
        owner,
        name="League teams",
        columns=_columns("team_key", "team_name", "hoops_id"),
        pk_columns=["team_key"],
        row_count=2,
    )
    own_teams = _datatable(
        db_session,
        project,
        name="Our teams",
        columns=_columns("team_key", "team_name", "hoops_id"),
        pk_columns=["team_key"],
        row_count=2,
    )
    staff = _datatable(
        db_session,
        project,
        name="Staff listing",
        columns=_columns("staff_id", "staff_name", "team_entity_id"),
        pk_columns=["staff_id"],
        row_count=10,
    )
    staff_rows: list[dict[str, Any]] = []
    _patch_rows(
        monkeypatch,
        {
            league_teams.id: [
                {"team_key": "wis", "team_name": "Badgers", "hoops_id": "100"},
                {"team_key": "min", "team_name": "Gophers", "hoops_id": "200"},
            ],
            own_teams.id: [
                {"team_key": "bb-wis", "team_name": "BB Wisconsin", "hoops_id": "100"},
                {"team_key": "bb-min", "team_name": "BB Minnesota", "hoops_id": "200"},
            ],
            staff.id: staff_rows,
        },
    )
    league_mapping = approve(db_session, owner, league_teams, team_config(league_teams))
    assert run(db_session, owner, league_mapping, league_teams).status == "completed"
    own_mapping = approve(db_session, project, own_teams, team_config(own_teams))
    assert run(db_session, project, own_mapping, own_teams).status == "completed"
    # Two league teams hold 300, so a record claiming it names no one team there.
    add_claimed_team(db_session, owner, namespace, name="Twin A", value="300")
    add_claimed_team(db_session, owner, namespace, name="Twin B", value="300")

    def bb(name: str) -> Entity:
        return db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id, col(Entity.canonical_name) == name
            )
        ).one()

    unclaimed = _team(db_session, project, "BB Unclaimed")
    torn = _team(db_session, project, "BB Torn")
    _claim(db_session, torn, namespace, "100")
    _claim(db_session, torn, namespace, "200")
    twin = add_claimed_team(db_session, project, namespace, name="BB Twin", value="300")
    merged_away = _team(db_session, project, "BB Old Wisconsin")
    with system_scope(db_session):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=bb("BB Wisconsin").id,
            duplicate_entity_ids=[merged_away.id],
            actor_id=None,
            canonical_name=None,
            note="same team",
        )
    db_session.commit()
    missing = uuid.uuid4()
    staff_rows.extend(
        [
            {"staff_id": "s1", "staff_name": "Ana", "team_entity_id": str(bb("BB Wisconsin").id)},
            {"staff_id": "s2", "staff_name": "Ben", "team_entity_id": str(bb("BB Minnesota").id)},
            {"staff_id": "s3", "staff_name": "Cal", "team_entity_id": str(merged_away.id)},
            {"staff_id": "s4", "staff_name": "Dee", "team_entity_id": str(unclaimed.id)},
            {"staff_id": "s5", "staff_name": "Eve", "team_entity_id": str(torn.id)},
            {"staff_id": "s6", "staff_name": "Fay", "team_entity_id": str(missing)},
            {"staff_id": "s7", "staff_name": "Gus", "team_entity_id": "bb-wis"},
            {"staff_id": "s8", "staff_name": "Hal", "team_entity_id": str(twin.id)},
            {"staff_id": "s9", "staff_name": "Ivy", "team_entity_id": ""},
        ]
    )
    return SimpleNamespace(
        owner=owner,
        staff=staff,
        staff_rows=staff_rows,
        own_mapping=own_mapping,
        namespace=namespace,
        unclaimed=unclaimed.id,
        torn=torn.id,
        missing=missing,
    )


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


def test_staff_link_to_league_teams_through_the_claims_of_the_records_they_name(
    db_session: Session, project: Project, listing
) -> None:
    owner, staff = listing.owner, listing.staff
    mapping = approve(db_session, project, staff, staff_config(staff, owner))

    result = run(db_session, project, mapping, staff)

    assert result.status == "completed", result.failures
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers"), ("Cal", "Badgers")}
    edges = list(db_session.scalars(select(EntityRelationship)))
    assert {edge.to_entity_project_id for edge in edges} == {owner.id}
    # Every non-blank cell that did not link is counted; none is dropped.
    assert result.unresolved_target_count == 5
    samples = _samples(db_session, project)
    # Failures about this project's own records name the cell and say why.
    assert {
        "relationship_type": "works_for",
        "target_identity": {"record_id": str(listing.unclaimed)},
        "reason": f"the team record holds no {NAMESPACE}",
    } in samples
    assert {
        "relationship_type": "works_for",
        "target_identity": {"record_id": str(listing.torn)},
        "reason": f"ambiguous: the team record holds 2 different {NAMESPACE} values",
    } in samples
    assert {
        "relationship_type": "works_for",
        "target_identity": {"record_id": str(listing.missing)},
        "reason": "no readable team record has this id",
    } in samples
    assert {
        "relationship_type": "works_for",
        "target_identity": {"record_id": "bb-wis"},
        "reason": "not a record id",
    } in samples
    # A value the league holds twice is the league's business: no values, one reason.
    assert {"relationship_type": "works_for", "reason": "target not resolved"} in samples
    assert len(samples) == 5


def test_naming_its_own_project_reads_its_own_records_and_waits_for_their_claim_writers(
    db_session: Session, project: Project, listing
) -> None:
    owner, staff = listing.owner, listing.staff
    mapping = approve(
        db_session,
        project,
        staff,
        staff_config(staff, owner, source_record_project_id=str(project.id)),
    )

    dependencies = resolved_mapping_dependency_ids(
        db_session, mapping=mapping, project_branch_id=None
    )
    result = run(db_session, project, mapping, staff)

    assert dependencies == [listing.own_mapping.id]
    assert result.status == "completed", result.failures
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers"), ("Cal", "Badgers")}


def test_an_unknown_record_type_and_a_mapping_based_entry_are_refused(
    db_session: Session, project: Project, listing
) -> None:
    owner, staff = listing.owner, listing.staff
    with pytest.raises(MappingValidationError, match="'coach' does not exist"):
        approve(
            db_session,
            project,
            staff,
            staff_config(staff, owner, source_record_entity_type="coach"),
        )
    db_session.rollback()
    with pytest.raises(MappingValidationError, match="needs source_record_entity_type"):
        approve(
            db_session,
            project,
            staff,
            staff_config(
                staff,
                owner,
                source_record_entity_type="",
                source_record_project_id=str(owner.id),
            ),
        )
    db_session.rollback()
    with pytest.raises(MappingValidationError, match="applies only to a target found by"):
        approve(
            db_session,
            project,
            staff,
            staff_config(
                staff,
                owner,
                target_identifier_namespace=None,
                target_mapping_id=str(uuid.uuid4()),
                target_identity_columns=["team_key"],
            ),
        )


@pytest.fixture
def broadcast(db_session: Session, project: Project, admin_user, listing):
    """A third project's team record, holding a league id, named by one more staff row."""

    broadcaster = add_project(db_session, admin_user.id, "Broadcaster")
    db_session.commit()
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=broadcaster.id, entity_types=["team"]
    )
    wisconsin = _team(db_session, broadcaster, "Broadcast Wisconsin")
    _claim(db_session, wisconsin, listing.namespace, "100")
    listing.staff_rows.append(
        {"staff_id": "s10", "staff_name": "Jo", "team_entity_id": str(wisconsin.id)}
    )
    return broadcaster


def test_another_projects_records_are_read_only_for_people_who_may_read_that_project(
    db_session: Session, project: Project, listing, broadcast
) -> None:
    owner, staff = listing.owner, listing.staff
    config = staff_config(staff, owner, source_record_project_id=str(broadcast.id))
    person = _person(db_session, project)
    _grant_owner_read(db_session, owner, person)

    with pytest.raises(MappingValidationError, match=f"you cannot read project {broadcast.id}"):
        require_readable_foreign_targets(
            db_session, user_or_id=person, project_id=project.id, mapping_config=config
        )
    mapping = approve(db_session, project, staff, config)
    _approved_by(db_session, mapping, person)
    blocked = run(db_session, project, db_session.get(TabularOntologyMapping, mapping.id), staff)

    assert blocked.status == "completed", blocked.failures
    assert links(db_session) == set()
    assert blocked.unresolved_target_count == 9
    assert _samples(db_session, project) == [
        {"relationship_type": "works_for", "reason": "referenced record project not readable"}
    ]

    _grant_owner_read(db_session, broadcast, person)
    seen = run(db_session, project, db_session.get(TabularOntologyMapping, mapping.id), staff)

    assert seen.status == "completed", seen.failures
    assert links(db_session) == {("Jo", "Badgers")}
    # Cells naming no record there are counted, and never say which records it holds.
    assert seen.unresolved_target_count == 8
    assert _samples(db_session, project) == [
        {"relationship_type": "works_for", "reason": "target not resolved"}
    ]
