"""Access change sets: an agent drafts, a person approves, and the database agrees.

The scenario mirrors a real coaching project. Athletes are restricted to the
record itself or an "everyone" key. Coaches see the athletes they manage
through a linked record, Viewers see everyone, and people who manage members
see the whole dimension.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin_access.change_set_schemas import AccessChange
from backend.api.admin_access.who_sees_what_schemas import WhoSeesWhatJob
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.change_sets import AccessChangeSet
from backend.models.access.guests import Guest
from backend.models.access.users import User
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.agent_input_requests import service as cards
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes import reads, service
from backend.modules.permissions.access_changes.apply import Approver, ChangeSetError
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.admin_writes import authorize_admin_read
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import definition_of
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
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
    ScopeOption,
)
from backend.modules.permissions.role_definitions import get_builtin_role, seed_builtin_roles
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.wire_shape import assert_wire_unchanged


@contextmanager
def _as_person(engine, f: AccessFixture):
    """A request-role session acting as the project owner, as the API runs it."""
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        yield session


def _run(owner_engine) -> None:
    drain(lambda: Session(owner_engine))


def _user(session: Session, f: AccessFixture, name: str) -> User:
    user = User(tenant_id=f.tenant, email=f"{uuid.uuid4().hex}@example.test", display_name=name)
    session.add(user)
    session.flush()
    return user


def _person(user_id: str) -> AuthUser:
    return AuthUser(
        user_id=user_id, email="owner@example.test", display_name="Owner", principal_kind="user"
    )


@pytest.fixture
def world(engine, owner_engine, access_fixture):
    """Three athletes, a coach who manages one, and a Viewer member."""
    f = access_fixture
    with Session(owner_engine) as session:
        seed_builtin_roles(session, tenant_id=f.tenant)
        viewer = get_builtin_role(session, "viewer", tenant_id=f.tenant)
        assert viewer is not None
        theo, vic = _user(session, f, "Theo Harlan"), _user(session, f, "Vic Viewer")
        athletes = [
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="athlete",
                canonical_name=f"Athlete {n}",
            )
            for n in (1, 2, 3)
        ]
        coach = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="coach", canonical_name="Coach T"
        )
        session.add_all([*athletes, coach])
        session.flush()
        session.add(
            EntityRelationship(
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=coach.id,
                to_entity_id=athletes[0].id,
                relationship_type="manages",
            )
        )
        session.execute(
            text(
                "INSERT INTO project_members(id, tenant_id, project_id, user_id, role_id) "
                "VALUES (:id, :t, :p, :u, :r)"
            ),
            {"id": uuid.uuid4(), "t": f.tenant, "p": f.project, "u": vic.id, "r": viewer.id},
        )
        # The owner holds full authority over the athlete dimension, as an access admin would.
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, "
                "holder_kind, holder_id, may_grant, may_assign, may_remove) "
                "VALUES (:t, :p, :d, 'user', :u, true, true, true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        session.commit()
        ids = {
            "theo": str(theo.id),
            "vic": str(vic.id),
            "viewer": viewer.id,
            "coach": coach.id,
            "athletes": [str(athlete.id) for athlete in athletes],
        }
    _run(owner_engine)
    yield f, ids, engine
    with owner_engine.begin() as connection:
        for statement in (
            "DELETE FROM access_change_sets WHERE project_id=:p",
            "DELETE FROM agent_input_requests WHERE project_id=:p",
            "DELETE FROM notifications WHERE project_id=:p",
            "DELETE FROM project_members WHERE project_id=:p",
            "DELETE FROM role_definitions WHERE project_id=:p",
        ):
            connection.execute(text(statement), {"p": f.project})


def _operations(f: AccessFixture, ids: dict, role_id: uuid.UUID) -> list[ops.Operation]:
    everyone_or_self = AlternativeValues(
        any_of=(
            ScopeOption(all_of=(RecordIdentity(),)),
            ScopeOption(all_of=(ConstantValues(values=("everyone",)),)),
        )
    )
    athletes = RecordSelector(
        asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"athlete"})
    )
    manages = RelatedValues(
        path=(RelationshipStep(relationship_type="manages", direction="outgoing"),),
        value=RecordIdentity(),
    )
    rules = {
        "Athletes are private": ClassificationRule(
            selector=athletes,
            scopes=(ClassificationScope(dimension_id=f.dimension, values=everyone_or_self),),
        ),
        "Coaches see who they manage": GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(GrantScope(dimension_id=f.dimension, values=manages),),
        ),
        "Viewers see everyone": GrantRule(
            selector=PrincipalSelector(source="role", selector_id=ids["viewer"]),
            scopes=(
                GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("everyone",))),
            ),
        ),
        "Member managers see all": GrantRule(
            selector=PrincipalSelector(
                source="capability", required_capability="project.member.manage"
            ),
            scopes=(GrantScope(dimension_id=f.dimension, whole_dimension=True),),
        ),
    }
    return [
        ops.CreateKey(dimension_id=f.dimension, value="everyone", name="Everyone"),
        *(
            ops.CreateRule(name=name, definition=definition_of(rule))
            for name, rule in rules.items()
        ),
        ops.CreateRole(
            id=role_id,
            key="athlete_manager",
            name="Athlete manager",
            copy_from_role_id=ids["viewer"],
        ),
        ops.SetMemberRole(user_id=uuid.UUID(ids["theo"]), role_id=role_id),
        ops.SetPersonLinks(
            principal_kind="user", principal_id=ids["theo"], entity_ids=[ids["coach"]]
        ),
    ]


def _draft(engine, f, operations, *, key: str | None = None, title="Coach access"):
    audits: list[str] = []
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        row, created = service.draft_change_set(
            session,
            project,
            ops.ChangeSetDraft(title=title, operations=operations, idempotency_key=key),
            drafter=uuid.UUID(f.principal.principal_id),
            api_key_id=None,
            via="mcp",
            actor=_person(f.principal.principal_id),
            audits=audits,
        )
        session.commit()
        service.deliver_audits(session, audits)
        return row.id, created


def _approver(f: AccessFixture) -> Approver:
    owner = f.principal.principal_id
    return Approver(
        user=_person(owner),
        actor=Actor(uuid.UUID(owner), administrator=False),
        tenant_capabilities=KNOWN_CAPABILITIES,
        project_capabilities=KNOWN_CAPABILITIES,
    )


def _decide(engine, owner_engine, f, change_id, action: str) -> None:
    audits: list[str] = []
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        row = session.get(AccessChangeSet, change_id)
        if action == "approve":
            service.approve(session, project, row, _approver(f), None, audits)
        elif action == "reject":
            service.reject(session, project, row, _person(f.principal.principal_id), "no", audits)
        else:
            service.revert(session, project, row, _approver(f), audits)
        session.commit()
        service.deliver_audits(session, audits)
        assert_wire_unchanged(AccessChange, reads.change_set_read(session, row))
    _run(owner_engine)


def _preview(owner_engine, f, change_id) -> dict:
    _run(owner_engine)
    with Session(owner_engine) as session:
        read = reads.change_set_read(session, session.get(AccessChangeSet, change_id))
    assert read["preview"]["status"] == "succeeded", read["preview"]
    assert_wire_unchanged(AccessChange, read)
    return read["preview"]["result"]


def _live(owner_engine, f, payload: dict) -> dict:
    with Session(owner_engine) as session:
        job = work.enqueue_job(session, f.project, "check_access", payload, None)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        result = work.get_job(session, f.project, job)
    assert result is not None and result["status"] == "succeeded", result
    assert_wire_unchanged(
        WhoSeesWhatJob,
        {"job_id": str(job), **{key: result[key] for key in ("status", "error", "result")}},
    )
    return result["result"]


def _counts(people: list[dict], ref: str) -> dict:
    return next(person for person in people if person["ref"] == ref)["groups"]


def test_preview_explains_each_person_in_plain_english(owner_engine, world):
    f, ids, engine = world
    change_id, created = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    assert created

    preview = _preview(owner_engine, f, change_id)

    athlete_group = next(group for group in preview["groups"] if group["entity_type"] == "athlete")
    assert athlete_group["total"] == 3
    theo = _counts(preview["people"], f"user:{ids['theo']}")[athlete_group["key"]]
    assert (theo["before"], theo["after"]) == (3, 1)
    assert theo["gained"] == [] and len(theo["lost"]) == 2
    vic = _counts(preview["people"], f"user:{ids['vic']}")[athlete_group["key"]]
    assert vic["after"] == 3
    descriptions = " ".join(rule["description"] for rule in preview["rules"])
    assert "manages" in descriptions
    assert all(rule.get("records_matched", 1) > 0 for rule in preview["rules"])


def test_approval_applies_everything_and_live_state_matches_preview(owner_engine, world):
    f, ids, engine = world
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    _preview(owner_engine, f, change_id)

    _decide(engine, owner_engine, f, change_id, "approve")

    with Session(owner_engine) as session:
        row = session.get(AccessChangeSet, change_id)
        card = session.get(AgentInputRequest, row.input_request_id)
        assert row.status == "applied" and row.inverse_operations
        assert card.status == "answered" and card.answer is True
    summary = _live(owner_engine, f, {"view": "summary", "change_set_id": str(change_id)})
    assert summary["preview_comparison"]["mismatches"] == 0
    assert summary["rules_applying"] == 0
    theo = _live(
        owner_engine,
        f,
        {"view": "person", "principal_kind": "user", "principal_id": ids["theo"]},
    )
    openable = [record for record in theo["records"] if record["can_open"]]
    assert [record["id"] for record in openable] == [ids["athletes"][0]]
    assert "manages" in openable[0]["reason"]
    record = _live(owner_engine, f, {"view": "record", "record_id": ids["athletes"][1]})
    by_ref = {person["ref"]: person for person in record["people"]}
    assert by_ref[f"user:{ids['vic']}"]["can_open"]
    assert not by_ref[f"user:{ids['theo']}"]["can_open"]


def test_revert_undoes_the_whole_change(owner_engine, world):
    f, ids, engine = world
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")

    _decide(engine, owner_engine, f, change_id, "revert")

    with Session(owner_engine) as session:
        reverted = session.get(AccessChangeSet, change_id)
        assert reverted.status == "reverted" and reverted.pending_cleanup is None
        # Past record access still names the key, so it stays, granting nothing.
        [kept] = reverted.applied_result["cleanup_left"]
        assert kept["op"] == "delete_key" and not kept["in_use"]
        assert "gives no one access" in kept["message"]
        assert not session.execute(
            text("SELECT count(*) FROM access_rules WHERE project_id=:p"), {"p": f.project}
        ).scalar_one()
        assert not session.execute(
            text("SELECT count(*) FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.project, "u": ids["theo"]},
        ).scalar_one()
        assert not session.execute(
            text("SELECT count(*) FROM access_principal_links WHERE project_id=:p"),
            {"p": f.project},
        ).scalar_one()
        assert not session.execute(
            text("SELECT count(*) FROM role_definitions WHERE project_id=:p"), {"p": f.project}
        ).scalar_one()


def test_after_revert_everyone_sees_every_athlete_again(owner_engine, world):
    f, ids, engine = world
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))
    _preview(owner_engine, f, change_id)
    _decide(engine, owner_engine, f, change_id, "approve")

    _decide(engine, owner_engine, f, change_id, "revert")

    record = _live(owner_engine, f, {"view": "record", "record_id": ids["athletes"][1]})
    assert all(person["can_open"] for person in record["people"])


def test_rejection_leaves_nothing_behind(owner_engine, world):
    f, ids, engine = world
    change_id, _ = _draft(engine, f, _operations(f, ids, uuid.uuid4()))

    _decide(engine, owner_engine, f, change_id, "reject")

    with Session(owner_engine) as session:
        row = session.get(AccessChangeSet, change_id)
        assert row.status == "rejected"
        assert session.get(AgentInputRequest, row.input_request_id).answer is False
        assert not session.execute(
            text("SELECT count(*) FROM access_rules WHERE project_id=:p"), {"p": f.project}
        ).scalar_one()
        assert not session.execute(
            text("SELECT count(*) FROM access_keys WHERE project_id=:p AND value='everyone'"),
            {"p": f.project},
        ).scalar_one()
    with pytest.raises(ChangeSetError) as caught:
        _decide(engine, owner_engine, f, change_id, "approve")
    assert caught.value.status == 409


def test_idempotency_key_returns_the_same_draft_and_refuses_a_different_one(owner_engine, world):
    f, ids, engine = world
    operations = [ops.CreateKey(dimension_id=f.dimension, value="everyone")]

    first, created = _draft(engine, f, operations, key="agent-run-1")
    again, created_again = _draft(engine, f, operations, key="agent-run-1")

    assert created and not created_again and first == again
    with pytest.raises(ChangeSetError) as caught:
        _draft(engine, f, operations, key="agent-run-1", title="Something else")
    assert caught.value.status == 409


def test_invalid_draft_is_refused_and_not_stored(owner_engine, world):
    f, _, engine = world
    missing = ops.UpdateRule(rule_id=uuid.uuid4(), expected_version=1, enabled=False)

    with pytest.raises(ChangeSetError) as caught:
        _draft(engine, f, [missing])

    assert caught.value.status == 404 and str(caught.value).startswith("Operation 1:")
    with Session(owner_engine) as session:
        assert not session.execute(
            text("SELECT count(*) FROM access_change_sets WHERE project_id=:p"), {"p": f.project}
        ).scalar_one()


def test_generic_card_answer_cannot_approve_an_access_change(owner_engine, world):
    f, _, engine = world
    change_id, _ = _draft(engine, f, [ops.CreateKey(dimension_id=f.dimension, value="everyone")])
    with Session(owner_engine) as session:
        project = session.get(Project, f.project)
        card = session.get(
            AgentInputRequest, session.get(AccessChangeSet, change_id).input_request_id
        )
        owner = uuid.UUID(f.principal.principal_id)
        with pytest.raises(cards.InputRequestConflict):
            cards.answer_input_request(
                session, project=project, row=card, answer=True, user_id=owner, actor=None
            )
        with pytest.raises(cards.InputRequestConflict):
            cards.dismiss_input_request(
                session, project=project, row=card, user_id=owner, actor=None
            )


def test_preview_warns_about_rules_that_match_nothing(owner_engine, world):
    f, _, engine = world
    nobody = ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"ghost"})
        ),
        scopes=(
            ClassificationScope(
                dimension_id=f.dimension, values=ConstantValues(values=("everyone",))
            ),
        ),
    )
    change_id, _ = _draft(
        engine, f, [ops.CreateRule(name="Ghosts", definition=definition_of(nobody))]
    )

    preview = _preview(owner_engine, f, change_id)

    assert [warning["code"] for warning in preview["warnings"]] == ["rule_matches_nothing"]


def test_preview_counts_a_guest_only_the_drafted_rule_names(owner_engine, world):
    f, ids, engine = world
    with Session(owner_engine) as session:
        guest = Guest(tenant_id=f.tenant, status="active", created_via="invite", display_name="Cam")
        session.add(guest)
        session.commit()
        guest_id = str(guest.id)
    private = ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"athlete"})
        ),
        scopes=(
            ClassificationScope(
                dimension_id=f.dimension, values=ConstantValues(values=("everyone",))
            ),
        ),
    )
    named = GrantRule(
        selector=PrincipalSelector(source="direct", principal_kind="guest", principal_id=guest_id),
        scopes=(GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("everyone",))),),
    )
    change_id, _ = _draft(
        engine,
        f,
        [
            ops.CreateKey(dimension_id=f.dimension, value="everyone", name="Everyone"),
            ops.CreateRule(name="Athletes are private", definition=definition_of(private)),
            ops.CreateRule(name="Cam sees everyone", definition=definition_of(named)),
        ],
    )

    preview = _preview(owner_engine, f, change_id)

    assert _counts(preview["people"], f"guest:{guest_id}")["entity:athlete"]["after"] == 3
    assert "rule_gives_nobody_access" not in [w["code"] for w in preview["warnings"]]


def _athletes_scoped_by(f: AccessFixture, values) -> ops.CreateRule:
    rule = ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"athlete"})
        ),
        scopes=(ClassificationScope(dimension_id=f.dimension, values=values),),
    )
    return ops.CreateRule(name="Athletes by team", definition=definition_of(rule))


@pytest.mark.parametrize(
    "values",
    [
        FieldValues(path=("team",)),
        RelatedValues(
            path=(RelationshipStep(relationship_type="manages", direction="incoming"),),
            value=FieldValues(path=("team",)),
        ),
    ],
    ids=["own_field", "related_field"],
)
def test_draft_refuses_a_field_path_that_names_no_record_field(owner_engine, world, values):
    # A record exposes its properties under "properties"; a bare "team" reads nothing,
    # which would require a key no one can hold and close every athlete to everyone.
    f, _, engine = world

    with pytest.raises(ChangeSetError) as caught:
        _draft(engine, f, [_athletes_scoped_by(f, values)])

    assert caught.value.status == 400
    assert '["properties", "team"]' in str(caught.value)


def test_preview_warns_when_a_rule_finds_no_value_and_closes_records(owner_engine, world):
    f, _, engine = world
    change_id, _ = _draft(
        engine, f, [_athletes_scoped_by(f, FieldValues(path=("properties", "team")))]
    )

    preview = _preview(owner_engine, f, change_id)

    closing = [w for w in preview["warnings"] if w["code"] == "rule_closes_records"]
    assert len(closing) == 1 and closing[0]["severity"] == "serious"
    assert "finds no value on 3 of 3 athletes" in closing[0]["message"]
    assert preview["rules"][0]["records_closed"] == 3
