"""New records in a governed project: holds follow the rule's types, inserts stay inert.

The project mirrors athlete visibility for managers: athletes carry their own
record key or the constant ``everyone`` key, a manager holds the keys of the
athletes ``managed_by`` their linked staff record, and the fixture principal is
that manager.
"""

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
    ScopeOption,
)
from backend.tests.integration.access.test_access_rules_engine import _review_rule_inputs
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _run(owner_engine) -> None:
    drain(lambda: Session(owner_engine))


def _actor(f: AccessFixture) -> Actor:
    return Actor(user_id=uuid.UUID(f.principal.principal_id), administrator=True)


def _entity(f: AccessFixture, entity_type: str, name: str, **fields) -> Entity:
    return Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type=entity_type,
        canonical_name=name,
        **fields,
    )


def _managed_by(f: AccessFixture, athlete: uuid.UUID, staff: uuid.UUID) -> EntityRelationship:
    return EntityRelationship(
        project_id=f.project,
        tenant_id=f.tenant,
        from_entity_id=athlete,
        to_entity_id=staff,
        relationship_type="managed_by",
    )


def _classify_athletes(session: Session, f: AccessFixture) -> None:
    """Athletes carry their own key or the shared `everyone` key."""
    rule = create_rule(
        session,
        f.project,
        _actor(f),
        name="Athlete records",
        rule=ClassificationRule(
            selector=RecordSelector(
                asset_kinds=frozenset({AssetKind.ENTITY}),
                entity_types=frozenset({"athlete_record"}),
            ),
            scopes=(
                ClassificationScope(
                    dimension_id=f.dimension,
                    values=AlternativeValues(
                        any_of=(
                            ScopeOption(all_of=(RecordIdentity(),)),
                            ScopeOption(all_of=(ConstantValues(values=("everyone",)),)),
                        )
                    ),
                ),
            ),
        ),
    )
    _review_rule_inputs(session, f, rule.id)


def _managers(session: Session, f: AccessFixture, staff: uuid.UUID) -> None:
    """The principal is linked to `staff` and holds the athletes managed by it."""
    session.execute(
        text(
            "INSERT INTO access_principal_links(tenant_id,project_id,principal_kind,"
            "principal_id,entity_id) VALUES (:t,:p,'user',:u,:e)"
        ),
        {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": staff},
    )
    rule = create_rule(
        session,
        f.project,
        _actor(f),
        name="Managers",
        rule=GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(
                GrantScope(
                    dimension_id=f.dimension,
                    values=RelatedValues(
                        path=(
                            RelationshipStep(relationship_type="managed_by", direction="incoming"),
                        ),
                        value=RecordIdentity(),
                    ),
                ),
            ),
        ),
    )
    # One approval of the existing inputs; later writes must not need another.
    _review_rule_inputs(session, f, rule.id)


def _visible(engine, f: AccessFixture, entity_type: str) -> set[str]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return set(
            session.execute(
                text("SELECT canonical_name FROM entities WHERE project_id=:p AND entity_type=:t"),
                {"p": f.project, "t": entity_type},
            ).scalars()
        )


def _holds(session: Session, f: AccessFixture) -> set[uuid.UUID]:
    return set(
        session.execute(
            text("SELECT target_id FROM lodge_private.access_record_holds WHERE project_id=:p"),
            {"p": f.project},
        ).scalars()
    )


@contextmanager
def _authorized(session: Session, f: AccessFixture, kind: str, targets: list[uuid.UUID]):
    """Write as the principal holding grant authority over the dimension."""
    session.execute(
        text(
            "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
            "holder_kind,holder_id,may_grant,may_assign,may_remove) "
            "VALUES (:t,:p,:d,'user',:u,true,true,true) ON CONFLICT DO NOTHING"
        ),
        {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
    )
    with grant_input_writer(
        session, f.project, uuid.UUID(f.principal.principal_id), kind=kind, target_ids=targets
    ):
        yield


@pytest.fixture
def managed(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        staff, managed_athlete = _entity(f, "staff_member", "S"), _entity(f, "athlete_record", "A1")
        unmanaged = _entity(f, "athlete_record", "A3")
        session.add_all([staff, managed_athlete, unmanaged])
        session.flush()
        session.add(_managed_by(f, managed_athlete.id, staff.id))
        session.commit()
        _classify_athletes(session, f)
        _managers(session, f, staff.id)
        session.commit()
        staff_id = staff.id
    _run(owner_engine)
    assert _visible(engine, f, "athlete_record") == {"A1"}
    return f, staff_id


def test_unselected_type_is_never_held(engine, owner_engine, managed):
    f, _ = managed
    with Session(owner_engine) as session:
        coach = _entity(f, "staff_member", "New coach")
        session.add(coach)
        session.commit()
        assert coach.id not in _holds(session, f)
    assert "New coach" in _visible(engine, f, "staff_member")


def test_selected_type_is_readable_by_its_writer_and_held_from_others(
    engine, owner_engine, managed
):
    f, _ = managed
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as writer:
        athlete = _entity(f, "athlete_record", "A2")
        writer.add(athlete)
        writer.flush()
        # The writing transaction finishes dependent writes and reads its row back.
        assert (
            writer.scalar(
                text("SELECT canonical_name FROM entities WHERE id=:id"), {"id": athlete.id}
            )
            == "A2"
        )
        athlete_id = athlete.id
        writer.commit()
    with Session(owner_engine) as session:
        assert athlete_id in _holds(session, f)
    assert "A2" not in _visible(engine, f, "athlete_record")
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert athlete_id not in _holds(session, f)
    # Unmanaged and not `everyone`-granted: classified, still hidden from the manager.
    assert _visible(engine, f, "athlete_record") == {"A1"}


def test_authorized_new_athlete_grants_without_reapproval_and_unlink_revokes(
    engine, owner_engine, managed
):
    f, staff = managed
    with Session(owner_engine) as session:
        athlete = _entity(f, "athlete_record", "A5")
        with _authorized(session, f, "entity", [athlete.id]):
            session.add(athlete)
            session.flush()
        session.commit()
        athlete_id = athlete.id
    _run(owner_engine)
    with Session(owner_engine) as session:
        edge = _managed_by(f, athlete_id, staff)
        with _authorized(session, f, "relationship", [edge.id]):
            session.add(edge)
            session.flush()
        session.commit()
        edge_id = edge.id
        approvals = session.scalar(
            text(
                "SELECT count(*) FROM access_input_approvals WHERE project_id=:p "
                "AND source_kind='existing'"
            ),
            {"p": f.project},
        )
    _run(owner_engine)
    assert _visible(engine, f, "athlete_record") == {"A1", "A5"}
    assert approvals == 2, "no further existing-input review was requested"
    with Session(owner_engine) as session:
        with _authorized(session, f, "relationship", [edge_id]):
            session.execute(text("DELETE FROM entity_relationships WHERE id=:id"), {"id": edge_id})
        session.commit()
    # A removed link keeps the committed grant until the refresh replaces it
    # (migration 0888): withdrawing it at commit withdrew every grant the rule
    # gave, from everyone in the project, until the refresh finished.
    assert "A5" in _visible(engine, f, "athlete_record")
    _run(owner_engine)
    assert _visible(engine, f, "athlete_record") == {"A1"}


def _rewrite_athlete(session: Session, f: AccessFixture, name: str, sport: str) -> None:
    """A mapping rerun: new property values and projection bookkeeping, same identity."""
    session.execute(
        text(
            "UPDATE entities SET properties=jsonb_build_object('sport',CAST(:sport AS text)),"
            "confidence=0.9,source_identity_key=:key "
            "WHERE project_id=:p AND canonical_name=:name"
        ),
        {"p": f.project, "name": name, "sport": sport, "key": f"row:{sport}"},
    )


def test_property_rewrite_keeps_manager_access_without_a_gap(engine, owner_engine, managed):
    f, staff = managed
    with Session(owner_engine) as session:
        _rewrite_athlete(session, f, "A1", "rowing")
        session.execute(
            text("UPDATE entity_relationships SET confidence=0.5 WHERE project_id=:p"),
            {"p": f.project},
        )
        # A relationship of a type no rule follows is not a grant input.
        coach = _entity(f, "staff_member", "Coach")
        session.add(coach)
        session.flush()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=coach.id,
                to_entity_id=staff,
                relationship_type="reports_to",
            )
        )
        session.commit()
        assert _holds(session, f) == set()
    # Immediately after the rewrite commits, before any governance pass.
    assert _visible(engine, f, "athlete_record") == {"A1"}
    _run(owner_engine)
    assert _visible(engine, f, "athlete_record") == {"A1"}


def test_archiving_a_managed_athlete_removes_it(engine, owner_engine, managed):
    f, _ = managed
    with Session(owner_engine) as session:
        athlete = session.scalar(
            text("SELECT id FROM entities WHERE project_id=:p AND canonical_name='A1'"),
            {"p": f.project},
        )
        with _authorized(session, f, "entity", [athlete]):
            session.execute(
                text("UPDATE entities SET archived_at=now() WHERE id=:id"), {"id": athlete}
            )
        session.commit()
    assert _visible(engine, f, "athlete_record") == set()
    _run(owner_engine)
    assert _visible(engine, f, "athlete_record") == set()


def test_unauthorized_writer_creates_records_but_not_followed_links(engine, owner_engine, managed):
    f, staff = managed
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as writer:
        athlete = _entity(f, "athlete_record", "A6")
        writer.add(athlete)
        writer.flush()
        athlete_id = athlete.id
        # A link of a type no rule follows is ordinary content too.
        writer.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=athlete_id,
                to_entity_id=staff,
                relationship_type="trained_with",
            )
        )
        writer.flush()
        # A followed link would give the manager a key: it needs authority.
        with pytest.raises(DBAPIError) as error, writer.begin_nested():
            writer.add(_managed_by(f, athlete_id, staff))
            writer.flush()
        assert error.value.orig.pgcode == "42501"
        writer.commit()
    _run(owner_engine)
    assert _visible(engine, f, "athlete_record") == {"A1"}
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.access_input_evidence WHERE target_id=:id"
                ),
                {"id": athlete_id},
            )
            == 0
        ), "the record was kept without access evidence"
    # Removing an existing, approved protected input still requires authority.
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as writer:
        approved = writer.scalar(
            text(
                "SELECT r.id FROM entity_relationships r JOIN entities e ON e.id=r.from_entity_id "
                "WHERE r.project_id=:p AND e.canonical_name='A1'"
            ),
            {"p": f.project},
        )
        assert approved is not None
        with pytest.raises(DBAPIError) as error:
            writer.execute(text("DELETE FROM entity_relationships WHERE id=:id"), {"id": approved})
        assert error.value.orig.pgcode == "42501"


def test_content_write_keeps_grants_that_read_no_records(owner_engine, managed):
    f, staff = managed
    with Session(owner_engine) as session:
        direct = create_rule(
            session,
            f.project,
            _actor(f),
            name="Direct",
            rule=GrantRule(
                selector=PrincipalSelector(
                    source="direct", principal_kind="user", principal_id=f.principal.principal_id
                ),
                scopes=(
                    GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("first",))),
                ),
            ),
        )
        session.commit()
    _run(owner_engine)

    def grants(session: Session) -> dict[str, int]:
        rows = session.execute(
            text(
                "SELECT CASE WHEN source_id=:direct THEN 'direct' ELSE 'linked' END, count(*) "
                "FROM access_principal_grants WHERE project_id=:p AND principal_id=:u GROUP BY 1"
            ),
            {"direct": direct.id, "p": f.project, "u": f.principal.principal_id},
        )
        return {source: count for source, count in rows.all()}

    with Session(owner_engine) as session:
        assert grants(session) == {"direct": 1, "linked": 1}
        athlete = _entity(f, "athlete_record", "A7")
        with _authorized(session, f, "entity", [athlete.id]):
            session.add(athlete)
            session.flush()
        edge = _managed_by(f, athlete.id, staff)
        with _authorized(session, f, "relationship", [edge.id]):
            session.add(edge)
            session.flush()
        # Inserts only add keys: nothing is withdrawn, the refresh adds the new one.
        assert grants(session) == {"direct": 1, "linked": 1}
        with _authorized(session, f, "relationship", [edge.id]):
            session.execute(text("DELETE FROM entity_relationships WHERE id=:id"), {"id": edge.id})
        # Removing a followed link keeps every committed grant; the queued
        # refresh replaces them with exactly what the rules give now.
        assert grants(session) == {"direct": 1, "linked": 1}
        edge = _managed_by(f, athlete.id, staff)
        with _authorized(session, f, "relationship", [edge.id]):
            session.add(edge)
            session.flush()
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert grants(session) == {"direct": 1, "linked": 2}


def test_the_hold_loop_sees_a_held_record_and_its_drain_releases_only_held_work(
    engine, owner_engine, managed
):
    """A write that places a hold is cleared by the held-record lane within one pass.

    Ordinary writes never asked a worker to run, so a held record waited for
    the one-minute drain and behind hour-long rule applications (Nov 2026).
    """
    from backend.modules.permissions.data_access.governance_worker import drain_held_batch
    from backend.workers import access_hold_loop

    f, _ = managed
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as writer:
        athlete = _entity(f, "athlete_record", "A6")
        writer.add(athlete)
        writer.flush()
        # Read before commit: once committed, the hold hides it from its writer too.
        athlete_id = athlete.id
        writer.commit()
    unrelated = str(uuid.uuid4())
    quarantined = uuid.uuid4()
    with owner_engine.begin() as connection:
        placed = connection.scalar(
            text(
                "SELECT clock_timestamp() - min(created_at) FROM lodge_private.access_record_holds "
                "WHERE project_id=:p AND target_id=:id"
            ),
            {"p": f.project, "id": athlete_id},
        )
        assert placed is not None and placed.total_seconds() < 60
        # Backdate it, as if the worker had been away for five minutes.
        connection.execute(
            text(
                "UPDATE lodge_private.access_record_holds "
                "SET created_at = now() - interval '300 seconds' WHERE target_id=:id"
            ),
            {"id": athlete_id},
        )
        # A quarantine waits for an owner's review by design: not a stale hold.
        connection.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds(project_id, target_kind, "
                "target_id, source_kind, operations, instance_id, created_at) VALUES "
                "(:p, 'entity', :id, 'maintenance', ARRAY['read'], :id, "
                "now() - interval '100000 seconds')"
            ),
            {"p": f.project, "id": quarantined},
        )
        # A re-check of a record that stays visible: the main drain's work, not this lane's.
        connection.execute(
            text(
                "INSERT INTO access_work(tenant_id, project_id, kind, asset_kind, target_id) "
                "VALUES (:t, :p, 'record', 'entity', :id)"
            ),
            {"t": f.tenant, "p": f.project, "id": unrelated},
        )

    kicks: list[bool] = []
    assert access_hold_loop.run_pass(owner_engine, lambda: kicks.append(True) or True)
    assert kicks == [True]
    assert access_hold_loop.HELD_RECORDS._value.get() >= 1
    assert 300 <= access_hold_loop.OLDEST_HOLD_SECONDS._value.get() < 100000

    try:
        while drain_held_batch(lambda: Session(owner_engine)):
            pass
        with Session(owner_engine) as session:
            assert athlete_id not in _holds(session, f)
            left = session.execute(
                text(
                    "SELECT target_id, status FROM access_work WHERE project_id=:p "
                    "AND kind='record'"
                ),
                {"p": f.project},
            ).all()
        assert [(row.target_id, row.status) for row in left] == [(unrelated, "queued")]
        # Classified, unmanaged and not `everyone`-granted: still hidden from the manager.
        assert _visible(engine, f, "athlete_record") == {"A1"}
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id=:p AND target_id=:id"),
                {"p": f.project, "id": unrelated},
            )
            connection.execute(
                text("DELETE FROM lodge_private.access_record_holds WHERE target_id=:id"),
                {"id": quarantined},
            )
