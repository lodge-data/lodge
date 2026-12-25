"""Access rules follow relationships through entity merges, as every graph read does.

A resolution merge archives its members and leaves their edges in place; the
active revision answers for them with the survivor. A rule that follows an edge
stored on a merged member must reach the survivor, and a survivor must keep the
edges stored on its members, or the record it classifies is hidden.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.branch_records import entity_relations
from backend.modules.permissions.data_access.dependents import entity_neighborhood
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    FieldValues,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _athlete,
    _classification,
    _direct_grant,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.merged_entities import merge_into

PLAYS_FOR = RelationshipStep(relationship_type="plays_for", direction="incoming")
RECORD_FOR = RelationshipStep(relationship_type="athlete_record_for", direction="incoming")
SAME_PERSON = RelationshipStep(relationship_type="same_person", direction="outgoing")


def _entity(f: AccessFixture, entity_type: str, name: str) -> Entity:
    return Entity(
        project_id=f.project, tenant_id=f.tenant, entity_type=entity_type, canonical_name=name
    )


def _edge(f: AccessFixture, kind: str, source: Entity, target: Entity) -> EntityRelationship:
    return EntityRelationship(
        project_id=f.project,
        tenant_id=f.tenant,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=kind,
    )


class Roster:
    """An organization whose player was merged after the roster linked the duplicate.

    ``member`` plays for ``organization`` and was merged into ``survivor``. One
    athlete record names the survivor, another names the member.
    """

    def __init__(self, session: Session, f: AccessFixture) -> None:
        self.organization = _entity(f, "organization", "Org")
        self.survivor = _entity(f, "person", "Player")
        self.member = _entity(f, "person", "Player (duplicate)")
        self.record = _athlete(f, "A1")
        self.member_record = _athlete(f, "A2")
        session.add_all(
            [self.organization, self.survivor, self.member, self.record, self.member_record]
        )
        session.flush()
        session.add_all(
            [
                _edge(f, "plays_for", self.member, self.organization),
                _edge(f, "athlete_record_for", self.record, self.survivor),
                _edge(f, "athlete_record_for", self.member_record, self.member),
                _edge(f, "same_person", self.member, self.survivor),
            ]
        )
        session.commit()
        merge_into(session, session.get(Project, f.project), self.survivor, self.member)


def _reached(session: Session, f: AccessFixture, step: RelationshipStep, origin: Entity) -> set:
    with selected_branch_scope(None):
        return {
            (found_origin, record["id"])
            for found_origin, record, _ in entity_relations(session, f.project, step, [origin.id])
        }


def test_traversal_resolves_merged_members_to_their_survivor(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        roster = Roster(session, f)
        # The far endpoint of an edge stored on a merged member is the survivor.
        assert _reached(session, f, PLAYS_FOR, roster.organization) == {
            (roster.organization.id, str(roster.survivor.id))
        }
        # The survivor keeps the edges stored on its members.
        assert _reached(session, f, RECORD_FOR, roster.survivor) == {
            (roster.survivor.id, str(roster.record.id)),
            (roster.survivor.id, str(roster.member_record.id)),
        }
        # An edge between the members of one survivor is internal to it.
        assert _reached(session, f, SAME_PERSON, roster.survivor) == set()


def test_organization_follows_a_merged_player_to_their_athletes(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        Roster(session, f)
        athletes = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, athletes.id)
        organizations = create_rule(
            session,
            f.project,
            _actor(f),
            name="Organizations follow their athletes",
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.ENTITY}),
                    entity_types=frozenset({"organization"}),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(PLAYS_FOR, RECORD_FOR),
                            value=FieldValues(path=("properties", "athlete_id")),
                        ),
                    ),
                ),
            ),
        )
        _review_rule_inputs(session, f, organizations.id)
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    _run(owner_engine)
    visible = _visible(engine, f)
    assert "Org" in visible
    assert "Athlete A1" in visible
    assert "Athlete A2" not in visible


def test_changes_reach_dependents_across_a_merge(owner_engine, access_fixture):
    """A change to the survivor's record reclassifies the organization its member plays for."""
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        roster = Roster(session, f)
        reached = entity_neighborhood(session, f.project, {roster.record.id}, 2)
        assert roster.organization.id in reached
        reached = entity_neighborhood(session, f.project, {roster.organization.id}, 2)
        assert {roster.record.id, roster.member_record.id} <= reached


def test_without_a_merge_the_archived_endpoint_stays_unreachable(owner_engine, access_fixture):
    """Archiving alone is not a merge: the edge leads nowhere."""
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        organization = _entity(f, "organization", "Org")
        retired = _entity(f, "person", "Retired")
        session.add_all([organization, retired])
        session.flush()
        session.add(_edge(f, "plays_for", retired, organization))
        retired.archived_at = utcnow()
        session.add(retired)
        session.commit()
        assert _reached(session, f, PLAYS_FOR, organization) == set()
