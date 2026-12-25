"""Rules decide who sees which record, end to end through the database policies."""

import importlib
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.guests import Guest, PrincipalRecordLink
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.authority import Actor, AuthorityRequired
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import create_rule, delete_rule, update_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def _athlete_rule() -> ClassificationRule:
    return ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"athlete"})
        ),
        scopes=(
            ClassificationScope(
                dimension_id=uuid.UUID(int=0), values=FieldValues(path=("properties", "athlete_id"))
            ),
        ),
    )


def _classification(f: AccessFixture, **overrides) -> ClassificationRule:
    base = _athlete_rule()
    scope = ClassificationScope(
        dimension_id=f.dimension, values=FieldValues(path=("properties", "athlete_id"))
    )
    return base.model_copy(update={"scopes": (scope,), **overrides})


def _direct_grant(f: AccessFixture, *values: str) -> GrantRule:
    return GrantRule(
        selector=PrincipalSelector(
            source="direct", principal_kind="user", principal_id=f.principal.principal_id
        ),
        scopes=(GrantScope(dimension_id=f.dimension, values=ConstantValues(values=values)),),
    )


def _actor(f: AccessFixture, *, administrator: bool = True) -> Actor:
    return Actor(user_id=uuid.UUID(f.principal.principal_id), administrator=administrator)


@contextmanager
def _authorized_input(session, f, kind, target):
    from backend.modules.permissions.data_access.grant_inputs import grant_input_writer

    session.execute(
        text(
            "INSERT INTO access_key_authorities(tenant_id,project_id,"
            "dimension_id,holder_kind,holder_id,may_grant,may_assign,"
            "may_remove) "
            "VALUES (:t,:p,:d,'user',:u,true,true,true) ON CONFLICT "
            "(project_id,dimension_id,key_id,holder_kind,holder_id) "
            "DO UPDATE SET may_grant=true,may_assign=true,may_remove=true"
        ),
        {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
    )
    with grant_input_writer(
        session, f.project, uuid.UUID(f.principal.principal_id), kind=kind, target_ids=[target]
    ):
        yield


def _review_rule_inputs(session, f, rule_id) -> uuid.UUID:
    """Explicitly approve a fixture's existing input population through its worker.

    Returns the approval's id; the caller commits.
    """
    session.execute(
        text(
            "INSERT INTO access_key_authorities(tenant_id,project_id,"
            "dimension_id,holder_kind,holder_id,may_grant,may_assign,"
            "may_remove) VALUES(:t,:p,:d,'user',:u,true,true,true) ON "
            "CONFLICT DO NOTHING"
        ),
        {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
    )
    approval = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO access_input_approvals(id,tenant_id,project_id,"
            "rule_id,rule_version,actor_id,source_kind) SELECT :id,"
            "tenant_id,project_id,id,version,:u,'existing' FROM "
            "access_rules WHERE id=:r"
        ),
        {"id": approval, "r": rule_id, "u": f.principal.principal_id},
    )
    session.execute(
        text(
            "INSERT INTO access_work(tenant_id,project_id,kind,payload,"
            "requested_by) VALUES(:t,:p,'input_approve',"
            "jsonb_build_object('approval_id',CAST(:id AS text)),:u)"
        ),
        {"t": f.tenant, "p": f.project, "id": approval, "u": f.principal.principal_id},
    )
    return approval


def _athlete(f: AccessFixture, athlete_id: str) -> Entity:
    return Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="athlete",
        canonical_name=f"Athlete {athlete_id}",
        properties={"athlete_id": athlete_id},
    )


def _visible(engine, f: AccessFixture) -> set[str]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return set(
            session.execute(
                text("SELECT canonical_name FROM entities WHERE project_id = :p"), {"p": f.project}
            ).scalars()
        )


def _run(owner_engine) -> int:
    return drain(lambda: Session(owner_engine))


def test_rules_restrict_records_and_grants_open_them(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        session.add_all([_athlete(f, "A1"), _athlete(f, "A2")])
        session.commit()
        classification = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, classification.id)
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    assert _run(owner_engine) >= 2
    assert _visible(engine, f) == {"Athlete A1"}


def test_new_records_are_hidden_until_classified(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        classification = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, classification.id)
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        athlete = _athlete(f, "A1")
        with _authorized_input(session, f, "entity", athlete.id):
            session.add(athlete)
            session.commit()
    # Created, queued, not yet classified: nobody holds the pending marker.
    assert _visible(engine, f) == set()
    _run(owner_engine)
    assert _visible(engine, f) == {"Athlete A1"}


def test_changing_a_record_moves_it_between_audiences(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        athlete = _athlete(f, "A1")
        session.add(athlete)
        session.commit()
        athlete_id = athlete.id
        classification = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, classification.id)
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Athlete A1"}
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", athlete_id):
            session.execute(
                text(
                    'UPDATE entities SET properties = \'{"athlete_id": "A9"}\'::json WHERE id = :id'
                ),
                {"id": athlete_id},
            )
        session.commit()
    assert _visible(engine, f) == set(), "changed records must close before the worker runs"
    _run(owner_engine)
    assert _visible(engine, f) == set()


def test_disabling_and_deleting_rules_withdraws_their_effect(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        session.add(_athlete(f, "A1"))
        session.commit()
        scope = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, scope.id)
        grant = create_rule(
            session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1")
        )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Athlete A1"}
    with Session(owner_engine) as session:
        update_rule(
            session, f.project, _actor(f), grant.id, expected_version=grant.version, enabled=False
        )
        session.commit()
    assert _visible(engine, f) == set(), "revocation must close before the worker runs"
    _run(owner_engine)
    assert _visible(engine, f) == set()
    with Session(owner_engine) as session:
        delete_rule(session, f.project, _actor(f), scope.id)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Athlete A1"}


def test_markings_need_clearance_and_authority(engine, owner_engine, access_fixture):
    f = access_fixture
    marking_rule = ClassificationRule(
        selector=RecordSelector(asset_kinds=frozenset({AssetKind.ENTITY})),
        markings=frozenset({f.marking}),
    )
    with Session(owner_engine) as session:
        session.add(_athlete(f, "A1"))
        session.commit()
        # An administrator has no exemption for markings.
        with pytest.raises(AuthorityRequired):
            create_rule(session, f.project, _actor(f), name="Mark", rule=marking_rule)
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, key_id, "
                "holder_kind, holder_id, may_assign, may_grant) SELECT :t, :p, k.dimension_id, "
                "k.id, "
                "'user', :u, true, true FROM access_keys k WHERE k.id = :k"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "k": f.marking},
        )
        create_rule(session, f.project, _actor(f), name="Mark", rule=marking_rule)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set()
    clearance = GrantRule(
        selector=PrincipalSelector(
            source="direct", principal_kind="user", principal_id=f.principal.principal_id
        ),
        clearances=frozenset({f.marking}),
    )
    with Session(owner_engine) as session:
        create_rule(session, f.project, _actor(f), name="Cleared", rule=clearance)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Athlete A1"}


def test_linked_record_grants_follow_relationships(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        athlete, parent = (
            _athlete(f, "A1"),
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="parent",
                canonical_name="Parent",
            ),
        )
        other = _athlete(f, "A2")
        session.add_all([athlete, parent, other])
        session.commit()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=parent.id,
                to_entity_id=athlete.id,
                relationship_type="parent_of",
            )
        )
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
                "principal_id, entity_id) VALUES (:t, :p, 'user', :u, :e)"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": parent.id},
        )
        classification = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, classification.id)
        step = RelationshipStep(relationship_type="parent_of", direction="outgoing")
        parent_rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Parents see their child",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(step,), value=FieldValues(path=("properties", "athlete_id"))
                        ),
                    ),
                ),
            ),
        )
        _review_rule_inputs(session, f, parent_rule.id)
        session.commit()
        relationship_id = session.execute(
            text("SELECT id FROM entity_relationships WHERE project_id = :p"), {"p": f.project}
        ).scalar_one()
    _run(owner_engine)
    assert _visible(engine, f) >= {"Athlete A1"}
    assert "Athlete A2" not in _visible(engine, f)
    # Unlinking the relationship removes the child's keys on the next drain.
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "relationship", relationship_id):
            session.execute(
                text("DELETE FROM entity_relationships WHERE id=:id"), {"id": relationship_id}
            )
        session.commit()
    _run(owner_engine)
    assert "Athlete A1" not in _visible(engine, f)


def test_a_branch_copy_does_not_take_the_record_from_its_manager(
    engine, owner_engine, access_fixture
):
    """Saving about an athlete on a branch copies them there; Main's record stays open."""
    f = access_fixture
    step = RelationshipStep(relationship_type="manages", direction="outgoing")
    with Session(owner_engine) as session:
        athlete, other = _athlete(f, "A1"), _athlete(f, "A2")
        manager = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="staff",
            canonical_name="Manager",
        )
        session.add_all([athlete, other, manager])
        session.commit()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=manager.id,
                to_entity_id=athlete.id,
                relationship_type="manages",
            )
        )
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
                "principal_id, entity_id) VALUES (:t, :p, 'user', :u, :e)"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": manager.id},
        )
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Test version")
        session.add(branch)
        session.commit()
        athlete_id, branch_id = athlete.id, branch.id
    with (
        tenant_scope(f.tenant),
        selected_branch_scope(branch_id),
        Session(owner_engine) as session,
    ):
        row = session.get(Entity, athlete_id)
        assert row is not None
        copy = ensure_working_copy(
            session, row, resource_kind="entity", display_name=row.canonical_name
        )
        assert copy.id != athlete_id
        session.commit()
    with Session(owner_engine) as session:
        rules = (
            _classification(
                f, scopes=(ClassificationScope(dimension_id=f.dimension, values=RecordIdentity()),)
            ),
            GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(path=(step,), value=RecordIdentity()),
                    ),
                ),
            ),
        )
        for name, rule in zip(("Athlete", "Managers see their athletes"), rules, strict=True):
            stored = create_rule(session, f.project, _actor(f), name=name, rule=rule)
            _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    assert "Athlete A1" in _visible(engine, f)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(
            text("SELECT count(*) FROM entities WHERE id = :id"), {"id": athlete_id}
        )

    # The upgrade rechecks what earlier evaluations stored: only the rule that
    # keys a record by the record itself, once.
    recheck = importlib.import_module("backend.migrations.versions.0981_recheck_identity_rules")
    with Session(owner_engine) as session:
        for _ in range(2):
            session.execute(text(recheck._REAPPLY))
        session.commit()
        queued = session.scalars(
            text(
                "SELECT r.name FROM access_work w JOIN access_rules r ON r.id=w.rule_id "
                "WHERE w.project_id=:p AND w.kind='rule_apply' AND w.status='queued'"
            ),
            {"p": f.project},
        ).all()
    assert queued == ["Athlete"]
    _run(owner_engine)
    assert "Athlete A1" in _visible(engine, f)


def _job(owner_engine, project, kind, payload):
    from backend.modules.permissions.data_access import work

    with Session(owner_engine) as session:
        job_id = work.enqueue_job(session, project, kind, payload, None)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        job = work.get_job(session, project, job_id)
    assert job is not None and job["status"] == "succeeded", job
    return job["result"]


def test_preview_counts_what_a_rule_would_change(owner_engine, access_fixture):
    from backend.modules.permissions.data_access.rule_store import definition_of

    f = access_fixture
    with Session(owner_engine) as session:
        session.add_all([_athlete(f, "A1"), _athlete(f, "A1"), _athlete(f, "A2")])
        session.commit()
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    _run(owner_engine)
    rule = _classification(f)
    first = _job(owner_engine, f.project, "rule_preview", {"rule": definition_of(rule)})
    assert first["matching"] == 3 and first["added"] == 3 and first["removed"] == 0
    by_keys = {tuple(group["scopes"][0]["keys"]): group for group in first["groups"]}
    assert by_keys[("a1",)]["records"] == 2 and by_keys[("a1",)]["people"] == 1
    assert by_keys[("A2 (new)",)]["people"] == 0
    # A grant preview lists who gains keys; nothing has been written.
    grant = _job(
        owner_engine, f.project, "rule_preview", {"rule": definition_of(_direct_grant(f, "a2"))}
    )
    assert grant["holding"] == 1 and grant["gaining_total"] == 1
    with Session(owner_engine) as session:
        assert not session.execute(
            text("SELECT 1 FROM access_requirement_contributions WHERE project_id = :p"),
            {"p": f.project},
        ).first()


def test_check_access_names_the_rule_that_decided(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        one, two = _athlete(f, "A1"), _athlete(f, "A2")
        session.add_all([one, two])
        session.commit()
        one_id, two_id = one.id, two.id
        classification = create_rule(
            session, f.project, _actor(f), name="Athlete scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, classification.id)
        create_rule(session, f.project, _actor(f), name="Direct", rule=_direct_grant(f, "a1"))
        session.commit()
    _run(owner_engine)
    base = {
        "principal_kind": "user",
        "principal_id": f.principal.principal_id,
        "asset_kind": "entity",
    }
    seen = _job(owner_engine, f.project, "check_access", {**base, "record_id": str(one_id)})
    assert seen["decision"] == "visible"
    assert seen["contributions"][0]["source"] == "Athlete scope"
    assert seen["held"][0]["source"] == "Direct"
    hidden = _job(owner_engine, f.project, "check_access", {**base, "record_id": str(two_id)})
    assert hidden["decision"] == "hidden"
    assert hidden["blocked_by"] == ["Athlete scope"]
    clause = hidden["contributions"][0]["clauses"][0]
    assert clause["any_of"] == ["A2"] and clause["satisfied"] is False


def test_sign_in_claims_grant_keys_on_every_login(engine, owner_engine, access_fixture):
    from backend.modules.permissions.data_access.claims import record_verified_claims
    from backend.modules.permissions.data_access.rules import ClaimValues

    f = access_fixture
    claim_rule = GrantRule(
        selector=PrincipalSelector(source="claim"),
        scopes=(GrantScope(dimension_id=f.dimension, values=ClaimValues(path=("department",))),),
    )
    with Session(owner_engine) as session:
        session.add_all([_athlete(f, "Quality"), _athlete(f, "Assembly")])
        session.commit()
        classification = create_rule(
            session, f.project, _actor(f), name="Scope", rule=_classification(f)
        )
        _review_rule_inputs(session, f, classification.id)
        create_rule(session, f.project, _actor(f), name="By claim", rule=claim_rule)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set()

    def sign_in(department: str) -> None:
        with Session(owner_engine) as session:
            record_verified_claims(
                session,
                f.tenant,
                "user",
                f.principal.principal_id,
                issuer="idp",
                claims={"department": department},
            )
            session.commit()
        _run(owner_engine)

    sign_in("Quality")
    assert _visible(engine, f) == {"Athlete Quality"}
    sign_in("Assembly")
    assert _visible(engine, f) == {"Athlete Assembly"}


def _guest_grants(owner_engine, f: AccessFixture, guest_id: uuid.UUID) -> int:
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT count(*) FROM access_principal_grants WHERE project_id=:p "
                "AND principal_kind='guest' AND principal_id=:g"
            ),
            {"p": f.project, "g": str(guest_id)},
        ).scalar_one()


def _set_guest_status(owner_engine, guest_id: uuid.UUID, status: str) -> None:
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE guests SET status=:s WHERE id=:g"), {"s": status, "g": guest_id}
        )
        session.commit()


def test_a_guest_linked_while_invited_gets_their_records_once_active(owner_engine, access_fixture):
    f = access_fixture
    guest_id = uuid.uuid4()
    with Session(owner_engine) as session:
        customer = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Jess"
        )
        athlete = _athlete(f, "A1")
        session.add_all([customer, athlete])
        session.commit()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=customer.id,
                to_entity_id=athlete.id,
                relationship_type="parent_of",
            )
        )
        session.add(
            Guest(
                id=guest_id,
                tenant_id=f.tenant,
                email="jess@example.test",
                status="invited",
                created_via="invite",
            )
        )
        session.flush()
        # Staff vouch for the link before the guest has ever signed in.
        session.add(
            PrincipalRecordLink(
                tenant_id=f.tenant,
                project_id=f.project,
                principal_kind="guest",
                principal_id=str(guest_id),
                entity_id=customer.id,
                identifier_kind="email",
                identifier_value="jess@example.test",
                status="verified",
                verified_at=datetime.now(timezone.utc),
                verified_by="staff",
            )
        )
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Guests see their own record",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    relationship_type="parent_of", direction="outgoing"
                                ),
                            ),
                            value=FieldValues(path=("properties", "athlete_id")),
                        ),
                    ),
                ),
            ),
        )
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)
    assert _guest_grants(owner_engine, f, guest_id) == 0

    # The first sign-in makes the guest active; that alone must refresh them.
    _set_guest_status(owner_engine, guest_id, "active")
    _run(owner_engine)
    assert _guest_grants(owner_engine, f, guest_id) > 0

    # Suspension withdraws the grants at once, before any worker runs.
    _set_guest_status(owner_engine, guest_id, "suspended")
    assert _guest_grants(owner_engine, f, guest_id) == 0
    _run(owner_engine)
    assert _guest_grants(owner_engine, f, guest_id) == 0
