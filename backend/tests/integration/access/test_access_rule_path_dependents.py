"""A change reaches only the records whose rule paths can read it.

Rules read a related record's field through a typed, directed path. A record
changed somewhere off every path cannot change anyone's access, so the worker
must not queue re-checks for the records merely near it. The Ground Stop
project queued about 24,000 re-checks for each airport status update although
its rules only read an airline's code through ``operated_by``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.bundled_relationships import bundled_endpoint_pairs
from backend.modules.permissions.data_access.dependents import (
    entity_neighborhood,
    entity_paths,
    path_dependents,
)
from backend.modules.permissions.data_access.governance_records import (
    entity_seeds,
    process_records,
)
from backend.modules.permissions.data_access.rule_store import StoredRule, create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    FieldValues,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.permissions.data_access.work import WorkItem
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.integration.access.test_access_rules_engine import _actor, _review_rule_inputs, _run
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.guest_access import owner_role
from backend.tests.support.merged_entities import merge_into

pytestmark = pytest.mark.integration

OPERATED_BY = RelationshipStep(relationship_type="operated_by", direction="outgoing")
REPLAY_OF = RelationshipStep(relationship_type="replay_of", direction="outgoing")
PLAYS_FOR = RelationshipStep(relationship_type="plays_for", direction="incoming")
RECORD_FOR = RelationshipStep(relationship_type="athlete_record_for", direction="incoming")
LINEAGE = RelationshipStep(domain="lineage", relationship_type="derived_from", direction="incoming")


def _entity(f: AccessFixture, entity_type: str, name: str, **properties) -> Entity:
    return Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type=entity_type,
        canonical_name=name,
        properties=properties,
    )


def _edge(f: AccessFixture, kind: str, source: Entity, target: Entity) -> EntityRelationship:
    return EntityRelationship(
        project_id=f.project,
        tenant_id=f.tenant,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=kind,
    )


def _stored(*paths: tuple[RelationshipStep, ...]) -> list[StoredRule]:
    rule = ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"flight_leg"})
        ),
        scopes=tuple(
            ClassificationScope(
                dimension_id=uuid.UUID(int=index),
                values=RelatedValues(
                    path=path, value=FieldValues(path=("properties", "airline_code"))
                ),
            )
            for index, path in enumerate(paths)
        ),
    )
    now = datetime.now(UTC)
    return [
        StoredRule(
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            kind="classification",
            name="Legs belong to their airline",
            enabled=True,
            rule=rule,
            managed_for=None,
            version=1,
            created_by=None,
            updated_by=None,
            created_at=now,
            updated_at=now,
        )
    ]


class Fleet:
    """A flight leg operated by an airline and departing an airport, and a replay of it."""

    def __init__(self, session: Session, f: AccessFixture) -> None:
        self.airline = _entity(f, "airline", "Airline", airline_code="OO")
        self.airport = _entity(f, "airport", "Airport", nas_status="ground_stop")
        self.leg = _entity(f, "flight_leg", "Leg", airline_code="OO")
        self.replay = _entity(f, "plan_replay", "Replay")
        self.note = _entity(f, "note", "Note on the leg")
        session.add_all([self.airline, self.airport, self.leg, self.replay, self.note])
        session.flush()
        self.operated = _edge(f, "operated_by", self.leg, self.airline)
        session.add_all(
            [
                self.operated,
                _edge(f, "departs_from", self.leg, self.airport),
                _edge(f, "replay_of", self.replay, self.leg),
                _edge(f, "about", self.note, self.leg),
            ]
        )
        session.commit()


def test_a_change_off_every_rule_path_reaches_only_itself(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        fleet = Fleet(session, f)
        reached = path_dependents(session, f.project, {fleet.airport.id}, [(OPERATED_BY,)])
        untyped = entity_neighborhood(session, f.project, {fleet.airport.id}, 1)
    assert reached == {fleet.airport.id}
    # The untyped walk reaches the leg through ``departs_from``, which no rule reads.
    assert fleet.leg.id in untyped


def test_an_outgoing_step_reaches_the_record_it_starts_from(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        fleet = Fleet(session, f)
        reached = path_dependents(session, f.project, {fleet.airline.id}, [(OPERATED_BY,)])
    assert reached == {fleet.airline.id, fleet.leg.id}


def test_a_two_step_path_is_reached_from_its_middle_and_its_end(owner_engine, access_fixture):
    f = access_fixture
    path = (REPLAY_OF, OPERATED_BY)
    with Session(owner_engine, expire_on_commit=False) as session:
        fleet = Fleet(session, f)
        from_end = path_dependents(session, f.project, {fleet.airline.id}, [path])
        from_middle = path_dependents(session, f.project, {fleet.leg.id}, [path])
        from_aside = path_dependents(session, f.project, {fleet.note.id}, [path])
    assert from_end == {fleet.airline.id, fleet.replay.id}
    assert from_middle == {fleet.leg.id, fleet.replay.id}
    assert from_aside == {fleet.note.id}


def test_a_changed_relationship_reaches_the_record_its_path_starts_from(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        fleet = Fleet(session, f)
        seeds = entity_seeds(session, f.project, AssetKind.RELATIONSHIP, [fleet.operated.id])
        reached = path_dependents(session, f.project, seeds, [(REPLAY_OF, OPERATED_BY)])
    assert fleet.replay.id in reached


def test_an_incoming_path_follows_edges_stored_on_merged_members(owner_engine, access_fixture):
    """An organization reads its players' athlete ids: organization <- plays_for <- person
    <- athlete_record_for <- athlete. A change to the athlete record of a merged duplicate
    reaches the organization the duplicate played for."""
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        organization = _entity(f, "organization", "Org")
        survivor = _entity(f, "person", "Player")
        member = _entity(f, "person", "Player (duplicate)")
        record = _entity(f, "athlete", "Athlete A1", athlete_id="a1")
        member_record = _entity(f, "athlete", "Athlete A2", athlete_id="a2")
        bystander = _entity(f, "organization", "Unrelated org")
        session.add_all([organization, survivor, member, record, member_record, bystander])
        session.flush()
        session.add_all(
            [
                _edge(f, "plays_for", member, organization),
                _edge(f, "athlete_record_for", record, survivor),
                _edge(f, "athlete_record_for", member_record, member),
                _edge(f, "sponsors", bystander, survivor),
            ]
        )
        session.commit()
        merge_into(session, session.get(Project, f.project), survivor, member)
        path = (PLAYS_FOR, RECORD_FOR)
        from_record = path_dependents(session, f.project, {record.id}, [path])
        from_member_record = path_dependents(session, f.project, {member_record.id}, [path])
    assert organization.id in from_record
    assert organization.id in from_member_record
    assert bystander.id not in from_record | from_member_record


def test_bundled_relationships_are_filtered_by_their_mapping_type(db_session, project):
    source, target, other, _, _, _ = _seed(db_session, project, None)
    step = RelationshipStep(relationship_type="plays", direction="outgoing")
    # The governance worker reads every namespace as the owner, outside row security.
    with owner_role(db_session):
        plays = bundled_endpoint_pairs(
            db_session, project.id, entities=[other.id], relationship_type="plays"
        )
        knows = bundled_endpoint_pairs(
            db_session, project.id, entities=[other.id], relationship_type="knows"
        )
        untyped = bundled_endpoint_pairs(db_session, project.id, entities=[other.id])
        reached = path_dependents(db_session, project.id, {other.id}, [(step,)])
    assert (source.id, other.id) in plays
    assert knows == set()
    assert (source.id, other.id) in untyped
    assert source.id in reached
    # ``target -> other`` is a physical ``knows`` edge, which a ``plays`` path does not cross.
    assert target.id not in reached


def test_entity_paths_keep_relationship_paths_and_refuse_mixed_ones():
    assert entity_paths(_stored((OPERATED_BY,), (OPERATED_BY,), (LINEAGE,))) == ((OPERATED_BY,),)
    assert entity_paths(_stored((OPERATED_BY,), (REPLAY_OF, LINEAGE))) is None


def _reached_work(session: Session, f: AccessFixture) -> set[str]:
    return set(
        session.execute(
            text(
                "SELECT target_id FROM access_work WHERE project_id=:p AND kind='record' "
                "AND status='queued' AND payload ? 'reached'"
            ),
            {"p": f.project},
        ).scalars()
    )


def test_the_worker_queues_rechecks_only_along_rule_paths(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        fleet = Fleet(session, f)
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Legs belong to their airline",
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.ENTITY}),
                    entity_types=frozenset({"flight_leg"}),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(OPERATED_BY,),
                            value=FieldValues(path=("properties", "airline_code")),
                        ),
                    ),
                ),
            ),
        )
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)

    def expand(entity: Entity) -> set[str]:
        with Session(owner_engine, expire_on_commit=False) as session:
            item = WorkItem(
                id=uuid.uuid4(),
                tenant_id=f.tenant,
                project_id=f.project,
                kind="record",
                asset_kind="entity",
                target_id=str(entity.id),
                principal_kind=None,
                rule_id=None,
                payload={"expand": True},
                processed=0,
                total=None,
                cursor=None,
                attempts=1,
                requested_by=None,
            )
            process_records(session, f.project, AssetKind.ENTITY, [item])
            queued = _reached_work(session, f)
            session.rollback()
            return queued

    assert expand(fleet.airport) == set()
    assert expand(fleet.airline) == {str(fleet.leg.id)}
