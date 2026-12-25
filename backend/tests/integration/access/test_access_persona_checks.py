"""Persona checks: personas held to their expectations and to what was accepted.

Uses the coaching project of ``test_access_change_sets`` after its access
change was approved: a new coach linked to Coach T opens one of three
athletes, a Viewer opens all three. The check runs on the governance worker
exactly as it does after access work finishes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.authz.capabilities import Capability
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.view_as import AccessCheckState, AccessPersona
from backend.models.base import utcnow
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.modules.permissions.view_as import check_confirm, checks, personas, routine_drift
from backend.modules.permissions.view_as.check_alerts import ALERT_VERB
from backend.modules.permissions.view_as.check_reasons import relationship_names
from backend.modules.permissions.view_as.subjects import Subject
from backend.tests.integration.access.test_access_change_sets import _as_person, _decide, _run
from backend.tests.integration.access.test_access_change_sets import world as world  # noqa: F401
from backend.tests.integration.access.test_access_view_as import _admin
from backend.tests.integration.access.test_access_view_as import coached as coached  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401


def _confirm_after(monkeypatch, window: timedelta) -> None:
    monkeypatch.setattr(check_confirm, "CONFIRM_AFTER", window)
    monkeypatch.setattr(checks, "CONFIRM_AFTER", window)


@pytest.fixture(autouse=True)
def confirm_at_once(monkeypatch):
    """Problems count when first found, unless a test holds them for confirming."""
    _confirm_after(monkeypatch, timedelta(0))


@pytest.fixture(autouse=True)
def ask_about_every_change(monkeypatch):
    """Any move counts as unusual, so a test sees it wait for a person."""
    monkeypatch.setattr(routine_drift, "FEW", 0)


@pytest.fixture
def checked(engine, owner_engine, coached):
    """Two personas, a checker who holds access.check, and the first check run."""
    f, ids, _ = coached
    with Session(owner_engine) as session:
        role = RoleDefinition(
            tenant_id=f.tenant,
            project_id=None,
            scope="tenant",
            key=f"view_as_admin_checker_{uuid.uuid4().hex[:8]}",
            name="Access checker",
            description="Checks access.",
            capabilities=[Capability.ACCESS_CHECK.value],
            builtin=False,
            public_label="member",
            grants_project_read=False,
        )
        session.add(role)
        session.flush()
        session.add(TenantRoleGrant(tenant_id=f.tenant, user_id=_admin(f), role_id=role.id))
        session.commit()
    with _as_person(engine, f) as session:
        project = session.get(Project, f.project)
        # A real person, so reverting the change (which deletes the manager
        # role) is not blocked by a persona holding that role.
        coach = personas.create(
            session, project, _admin(f), "Theo", Subject(kind="user", subject_id=ids["theo"])
        )
        viewer = personas.create(
            session,
            project,
            _admin(f),
            "Any viewer",
            Subject(kind="hypothetical_member", role_id=ids["viewer"]),
        )
        session.commit()
        named = {"coach": str(coach.id), "viewer": str(viewer.id)}
    _check(owner_engine, f)
    yield f, ids, named
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM access_check_states WHERE project_id=:p"), {"p": f.project}
        )
        connection.execute(
            text("DELETE FROM domain_events WHERE project_id=:p AND verb=:v"),
            {"p": f.project, "v": ALERT_VERB},
        )


def _check(owner_engine, f, trigger: str = "manual") -> AccessCheckState:
    with Session(owner_engine) as session:
        checks.enqueue(session, f.project, trigger, None)
        session.commit()
    _run(owner_engine)
    return _state(owner_engine, f)


def _state(owner_engine, f) -> AccessCheckState:
    with Session(owner_engine) as session:
        state = session.exec(
            select(AccessCheckState).where(AccessCheckState.project_id == f.project)
        ).first()
        assert state is not None
        session.expunge(state)
        return state


def _athlete_group(state: AccessCheckState) -> str:
    return next(g["key"] for g in state.result["groups"] if g["entity_type"] == "athlete")


def _alerts(owner_engine, f) -> int:
    """Alerts the fixture's administrator received; others in the database get their own."""
    with Session(owner_engine) as session:
        return session.execute(
            text(
                "SELECT count(*) FROM notifications WHERE project_id=:p AND verb=:v "
                "AND user_id=CAST(:u AS uuid)"
            ),
            {"p": f.project, "v": ALERT_VERB, "u": str(_admin(f))},
        ).scalar_one()


def test_first_check_accepts_what_each_persona_opens(owner_engine, checked):
    f, ids, named = checked
    state = _state(owner_engine, f)
    athlete = _athlete_group(state)
    assert state.status == "passing" and state.fingerprint is None
    counts = {p["name"]: p["groups"][athlete]["count"] for p in state.result["personas"]}
    assert counts == {"Theo": 1, "Any viewer": 3}
    assert state.baseline[named["coach"]][athlete]["coverage"] == "some"
    assert state.baseline[named["coach"]][athlete]["ids"] == [ids["athletes"][0]]
    assert state.baseline[named["viewer"]][athlete]["coverage"] == "all"
    assert _alerts(owner_engine, f) == 0


def _link_second_athlete(engine, f, ids) -> uuid.UUID:
    """Link Coach T to a second athlete, so Theo opens one more athlete."""
    link = uuid.uuid4()
    with _as_person(engine, f) as session:
        authorize_admin_transaction(
            session,
            f.project,
            _admin(f),
            operation="grant_inputs",
            targets=[f"relationship:{link}"],
        )
        session.add(
            EntityRelationship(
                id=link,
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=ids["coach"],
                to_entity_id=uuid.UUID(ids["athletes"][1]),
                relationship_type="manages",
            )
        )
        session.commit()
    return link


def test_data_that_moves_access_is_raised_once_and_accepted(engine, owner_engine, checked):
    f, ids, named = checked
    _link_second_athlete(engine, f, ids)
    # The link is access work for the project; once it settles, the drain checks again.
    _run(owner_engine)
    state = _state(owner_engine, f)
    assert state.trigger == "access_changed", state.result
    assert state.status == "failing"
    [moved] = state.result["drift"]
    assert moved["persona_id"] == named["coach"]
    assert moved["gained"] == [ids["athletes"][1]] and moved["lost"] == []
    assert state.result["names"][ids["athletes"][1]] == "Athlete 2"
    # Each listed record says why the persona opens it, never when it was created.
    assert "manages this athlete" in moved["reasons"][ids["athletes"][1]], moved["reasons"]
    assert not moved["reasons"][ids["athletes"][1]].startswith("because")
    assert "created" not in state.result
    assert _alerts(owner_engine, f) == 1
    # The same problem found again does not alert again.
    state = _check(owner_engine, f)
    assert state.status == "failing" and _alerts(owner_engine, f) == 1

    with Session(owner_engine) as session:
        with pytest.raises(checks.CheckConflict):
            checks.accept_drift(session, f.project, _admin(f), "0" * 64)
        checks.accept_drift(session, f.project, _admin(f), state.fingerprint)
        session.commit()
    state = _state(owner_engine, f)
    athlete = _athlete_group(state)
    assert state.status == "passing" and state.result["drift"] == []
    accepted = state.baseline[named["coach"]][athlete]
    assert accepted["because"] == "accepted" and accepted["accepted_by"] == str(_admin(f))
    assert sorted(accepted["ids"]) == sorted(ids["athletes"][:2])
    assert _check(owner_engine, f).status == "passing"


def _age_confirming(owner_engine, f, by: timedelta) -> None:
    """Move when each confirming problem was first seen back by ``by``."""
    with Session(owner_engine) as session:
        state = session.exec(
            select(AccessCheckState).where(AccessCheckState.project_id == f.project)
        ).one()
        held = state.result["confirming"]
        state.result = {
            **state.result,
            "confirming": {
                kind: [
                    {
                        **item,
                        "first_seen": (datetime.fromisoformat(item["first_seen"]) - by).isoformat(),
                    }
                    for item in items
                ]
                for kind, items in held.items()
            },
        }
        if state.confirm_due_at is not None:
            state.confirm_due_at -= by
        session.add(state)
        session.commit()


def test_a_new_change_fails_only_once_a_later_check_confirms_it(
    engine, owner_engine, checked, monkeypatch
):
    f, ids, named = checked
    _confirm_after(monkeypatch, timedelta(minutes=5))
    _link_second_athlete(engine, f, ids)
    _run(owner_engine)
    state = _state(owner_engine, f)
    # Seen once: held for confirming, not failing, nobody alerted.
    assert state.status == "passing", state.result
    assert state.result["drift"] == []
    [held] = state.result["confirming"]["drift"]
    assert held["persona_id"] == named["coach"] and held["gained"] == [ids["athletes"][1]]
    assert "manages this athlete" in held["reasons"][ids["athletes"][1]]
    assert _alerts(owner_engine, f) == 0
    # A check before the window passes keeps holding it.
    state = _check(owner_engine, f)
    assert state.status == "passing" and len(state.result["confirming"]["drift"]) == 1
    with Session(owner_engine) as session:
        row = session.exec(
            select(AccessCheckState).where(AccessCheckState.project_id == f.project)
        ).one()
        assert checks.due_trigger(row, now=utcnow(), git_sha=None, is_settled=lambda: True) is None
    # Once the window passed, the worker checks again and the change is confirmed.
    _age_confirming(owner_engine, f, timedelta(minutes=6))
    _run(owner_engine)
    state = _state(owner_engine, f)
    assert state.trigger == "confirm", state.result
    assert state.status == "failing"
    [moved] = state.result["drift"]
    assert moved["gained"] == [ids["athletes"][1]]
    assert state.result["confirming"] == {"violations": [], "drift": []}
    assert _alerts(owner_engine, f) == 1


def test_one_change_can_be_accepted_on_its_own(engine, owner_engine, checked):
    f, ids, named = checked
    _link_second_athlete(engine, f, ids)
    _run(owner_engine)
    state = _state(owner_engine, f)
    [moved] = state.result["drift"]
    with Session(owner_engine) as session:
        with pytest.raises(checks.UnknownDrift):
            checks.accept_drift(
                session,
                f.project,
                _admin(f),
                state.fingerprint,
                [(named["viewer"], moved["group"])],
            )
        session.rollback()
        accepted = checks.accept_drift(
            session,
            f.project,
            _admin(f),
            state.fingerprint,
            [(named["coach"], moved["group"])],
        )
        session.commit()
    assert accepted == [{"persona_id": named["coach"], "group": moved["group"]}]
    state = _state(owner_engine, f)
    assert state.status == "passing" and state.result["drift"] == []
    assert state.baseline[named["coach"]][moved["group"]]["because"] == "accepted"


def test_a_held_record_keeps_what_was_accepted_for_it(owner_engine, checked):
    """A record held while its access is worked out is not lost by those who opened it."""
    f, ids, named = checked
    with Session(owner_engine) as session:
        rule_id = session.execute(
            text("SELECT id FROM access_rules WHERE project_id=:p ORDER BY created_at LIMIT 1"),
            {"p": f.project},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds "
                "(project_id,target_kind,target_id,rule_id,instance_id,operations) "
                "VALUES (:p,'entity',:t,:r,:t,ARRAY['read'])"
            ),
            {"p": f.project, "t": ids["athletes"][0], "r": rule_id},
        )
        session.commit()
    try:
        state = _check(owner_engine, f)
        assert state.status == "passing", state.result
        assert state.result["drift"] == [] and state.result["confirming"]["drift"] == []
        athlete = _athlete_group(state)
        assert state.baseline[named["coach"]][athlete]["ids"] == [ids["athletes"][0]]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lodge_private.access_record_holds WHERE project_id=:p"),
                {"p": f.project},
            )


def test_a_check_that_access_work_overlapped_is_discarded(owner_engine, checked, monkeypatch):
    """Work claimed while the check read may be half applied, so the check runs again."""
    f, _, _ = checked
    before = _state(owner_engine, f)
    real = checks.database_visible

    def visible_while_work_starts(session, project_id, model):
        with Session(owner_engine) as other:
            checks.mark_changed(other, [project_id])
            other.commit()
        return real(session, project_id, model)

    monkeypatch.setattr(checks, "database_visible", visible_while_work_starts)
    with Session(owner_engine) as session:
        checks.enqueue(session, f.project, "manual", None)
        session.commit()
    from backend.modules.permissions.data_access.governance_worker import _drain_batches

    _drain_batches(lambda: Session(owner_engine), 1)
    state = _state(owner_engine, f)
    assert state.checked_at == before.checked_at, "a half-applied check must not be saved"
    assert state.dirty_since is not None
    # Once nothing moves while it reads, the check runs and is saved.
    monkeypatch.setattr(checks, "database_visible", real)
    _run(owner_engine)
    state = _state(owner_engine, f)
    assert state.checked_at > before.checked_at and state.dirty_since is None


def test_a_relationship_is_named_by_the_records_it_links(engine, owner_engine, checked):
    f, ids, _ = checked
    link = _link_second_athlete(engine, f, ids)
    with Session(owner_engine) as session:
        named = relationship_names(session, f.project, {str(link), str(uuid.uuid4())})
        # Another project's relationship, or a missing one, is never named here.
        elsewhere = relationship_names(session, uuid.uuid4(), {str(link)})
    assert named == {str(link): "Coach T manages Athlete 2"}
    assert elsewhere == {}


def test_an_approved_change_explains_the_drift_it_causes(engine, owner_engine, checked):
    f, _, named = checked
    with Session(owner_engine) as session:
        change_id = session.execute(
            text("SELECT id FROM access_change_sets WHERE project_id=:p AND status='applied'"),
            {"p": f.project},
        ).scalar_one()
    # Reverting removes the athlete rule, so every persona opens every athlete
    # again. The revert's own drain checks once access settles.
    _decide(engine, owner_engine, f, change_id, "revert")
    state = _state(owner_engine, f)
    assert state.trigger == "access_changed", state.result
    assert state.status == "passing", state.result
    [explained] = state.result["explained"]
    # Theo's membership came with the change, so the revert takes his athlete away.
    assert explained["persona_id"] == named["coach"] and explained["lost"] == 1
    assert explained["change_set_id"] == str(change_id)
    [athlete] = state.baseline[named["coach"]]
    assert state.baseline[named["coach"]][athlete]["coverage"] == "none"
    assert state.baseline[named["coach"]][athlete]["because"] == "change_set"
    assert _alerts(owner_engine, f) == 0


def test_expectations_hold_even_where_no_rule_restricts(engine, owner_engine, checked):
    f, ids, named = checked
    with Session(owner_engine) as session:
        row = session.get(AccessPersona, uuid.UUID(named["viewer"]))
        row.expectations = [{"group": "entity:coach", "expect": "none"}]
        session.add(row)
        session.commit()
    state = _check(owner_engine, f, "expectations_changed")
    [broken] = state.result["violations"]
    assert broken["persona_id"] == named["viewer"] and broken["expect"] == "none"
    assert broken["records"] == [str(ids["coach"])]
    assert state.result["names"][str(ids["coach"])] == "Coach T"
    assert state.status == "failing" and _alerts(owner_engine, f) == 1

    # Accepting drift never accepts a broken expectation away.
    with Session(owner_engine) as session:
        checks.accept_drift(session, f.project, _admin(f), state.fingerprint)
        session.commit()
    assert _state(owner_engine, f).status == "failing"

    with Session(owner_engine) as session:
        row = session.get(AccessPersona, uuid.UUID(named["viewer"]))
        row.expectations = [{"group": "entity:coach", "expect": "all"}]
        session.add(row)
        session.commit()
    state = _check(owner_engine, f, "expectations_changed")
    assert state.status == "passing" and state.alerted_fingerprint is None


def test_a_check_waits_while_access_is_still_applying(owner_engine, checked):
    f, _, _ = checked
    checked_at = _state(owner_engine, f).checked_at
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_work(tenant_id, project_id, kind, principal_kind, target_id) "
                "VALUES (:t, :p, 'principal', 'user', :u)"
            ),
            {"t": f.tenant, "p": f.project, "u": str(_admin(f))},
        )
        checks.mark_changed(session, [f.project])
        session.commit()
        assert not checks.settled(session, f.project)
        state = session.exec(
            select(AccessCheckState).where(AccessCheckState.project_id == f.project)
        ).one()
        due = checks.due_trigger(
            state,
            now=checked_at,
            git_sha=None,
            is_settled=lambda: checks.settled(session, f.project),
        )
        assert due is None
    # Once the drain applied it, the waiting check runs.
    _run(owner_engine)
    state = _state(owner_engine, f)
    assert state.trigger == "access_changed" and state.checked_at > checked_at
    assert state.dirty_since is None
