"""Another person's private item must not take the in-app agent's tools away."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.agent.delegation import resolve_agent_delegation
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access import sharing
from backend.tests.integration.apps.test_library_my_files import (
    Team,
    _create,
    _drain,
    _reads,
    person,
)
from backend.tests.integration.apps.test_library_my_files import team as team
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.guest_access import (
    define_dimension,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.integration


def _tool(name: str) -> Any:
    return SimpleNamespace(
        name=lambda: name, is_read_only=lambda: False, delegation_capabilities=lambda: None
    )


def _tools(engine: Engine, t: Team, who: uuid.UUID) -> tuple[bool, bool, bool]:
    """(sees every tuple, may change apps through the agent, told of a limit)."""
    with person(engine, t, who) as session:
        everything = session.scalar(
            text("SELECT lodge_project_unrestricted_access(:p)"), {"p": t.f.project}
        )
    delegation = resolve_agent_delegation(
        session_factory=lambda: Session(engine),
        project_id=t.f.project,
        auth_user=AuthUser(
            user_id=str(who), email="p@example.test", display_name="P", tenant_id=t.f.tenant
        ),
        tools=[_tool("control_app_workspace"), _tool("query_ontology")],
    )
    return (
        bool(everything),
        "control_app_workspace" in delegation.tool_names,
        delegation.limited_by_data_access,
    )


def _entity(engine: Engine, t: Team) -> uuid.UUID:
    with person(engine, t, t.bob) as session:
        record = Entity(
            project_id=t.f.project,
            tenant_id=t.f.tenant,
            entity_type="account",
            canonical_name=f"Account {uuid.uuid4().hex[:6]}",
        )
        session.add(record)
        session.commit()
        return record.id


def test_a_colleagues_private_item_stays_hidden_and_keeps_the_tools(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    t = team
    assert _tools(engine, t, t.bob) == (True, True, False)
    with person(engine, t, t.alice, personal=True) as session:
        private = _create(session, t, "Alice's notes")
    assert _tools(engine, t, t.bob) == (False, True, False)
    assert _tools(engine, t, t.admin) == (False, True, False)
    assert not _reads(engine, t, t.bob, private)
    assert not _reads(engine, t, t.admin, private)


def test_an_item_shared_to_view_only_still_limits_its_viewer(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        doc = _create(session, t, "Plan")
    with person(engine, t, t.alice) as session:
        state = sharing.sharing_state(session, t.f.project, "document", doc, t.alice)
        sharing.update_sharing(
            session,
            t.f.project,
            "document",
            doc,
            t.alice,
            expected_revision=state["revision"],
            general_access="restricted",
            recipients=[
                {"principal_kind": "user", "principal_id": str(t.alice), "role": "editor"},
                {"principal_kind": "user", "principal_id": str(t.bob), "role": "viewer"},
            ],
        )
        session.commit()
    _drain(owner_engine, monkeypatch)
    assert _reads(engine, t, t.bob, doc)
    assert _tools(engine, t, t.bob) == (False, False, True)


@pytest.mark.parametrize("rule", ["record", "operation", "field operation"])
def test_any_other_restriction_still_limits_the_tools(
    engine: Engine, owner_engine: Engine, team: Team, rule: str
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        _create(session, t, "Alice's notes")
    record = _entity(engine, t)
    with Session(owner_engine) as session:
        project = session.get(Project, t.f.project)
        assert project is not None
        rep = define_dimension(session, project, "rep", ["east"])
        if rule == "record":
            restrict_record(session, rep, "entities", record, "east")
        else:
            restrict_operation(
                session,
                rep,
                "entity",
                record,
                "write",
                "east",
                property_name="price" if rule == "field operation" else None,
            )
        session.commit()
    assert _tools(engine, t, t.bob) == (False, False, True)


def test_a_sharing_key_on_one_operation_still_limits(
    engine: Engine, owner_engine: Engine, team: Team
) -> None:
    """A share's own key counts as private only where it hides the whole item."""
    t = team
    record = _entity(engine, t)
    with Session(owner_engine) as session:
        project = session.get(Project, t.f.project)
        assert project is not None
        share = define_dimension(session, project, f"sharing_{uuid.uuid4().hex}", ["item"])
        restrict_operation(session, share, "entity", record, "write", "item")
        session.commit()
    assert _tools(engine, t, t.bob) == (False, False, True)


def test_a_person_outside_the_project_tenant_is_refused(engine: Engine, team: Team) -> None:
    t = team
    with person(engine, t, t.bob) as session:
        session.execute(
            text("SELECT set_config('lodge.tenant_id', :other, true)"),
            {"other": str(uuid.uuid4())},
        )
        assert (
            session.scalar(
                text("SELECT lodge_project_hides_only_private_items(:p)"), {"p": t.f.project}
            )
            is False
        )
