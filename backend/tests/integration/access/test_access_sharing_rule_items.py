"""Access control's Rules list names the item behind every sharing rule."""

from __future__ import annotations

import uuid
from collections import Counter

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.api.admin_access.rules import _shared_items
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access import sharing
from backend.tests.integration.apps.test_library_my_files import (
    Team,
    _create,
    _drain,
    person,
)
from backend.tests.integration.apps.test_library_my_files import team as team  # noqa: F401
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401


def _sharing_rules(owner_engine: Engine, t: Team) -> dict[uuid.UUID, str]:
    with Session(owner_engine) as session:
        rows = session.execute(
            text(
                "SELECT id, name FROM access_rules WHERE project_id = :p "
                "AND split_part(managed_for, ':', 1) = 'sharing'"
            ),
            {"p": t.f.project},
        ).all()
    return {row.id: row.name for row in rows}


def _share_with_bob(engine: Engine, t: Team, doc: uuid.UUID) -> None:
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
                {"principal_kind": "user", "principal_id": str(t.alice), "role": "viewer"},
                {"principal_kind": "user", "principal_id": str(t.bob), "role": "editor"},
            ],
        )
        session.commit()


def test_each_sharing_rule_names_its_item_for_people_who_can_open_it(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        shared = _create(session, t, "Shared plan")
        kept = _create(session, t, "Private plan")
    _share_with_bob(engine, t, shared)
    _drain(owner_engine, monkeypatch)
    rules = _sharing_rules(owner_engine, t)
    # Alice's own grant on each item, Bob's view grant, and Bob's edit grant.
    assert len(rules) == 4

    with person(engine, t, t.alice) as session:
        items = _shared_items(session, t.f.project)
    assert set(items) == set(rules)
    assert {item["kind"] for item in items.values()} == {"document"}
    assert Counter(item["id"] for item in items.values()) == {shared: 3, kept: 1}
    assert {item["id"]: item["name"] for item in items.values()} == {
        shared: "Shared plan",
        kept: "Private plan",
    }
    assert all(item["kind_label"] for item in items.values())

    # An administrator who cannot open Alice's My files still sees which rules
    # belong together, but never the names of items they cannot open.
    with person(engine, t, t.admin) as session:
        hidden = _shared_items(session, t.f.project)
    assert {rule_id: item["id"] for rule_id, item in hidden.items()} == {
        rule_id: item["id"] for rule_id, item in items.items()
    }
    assert all(item["name"] is None for item in hidden.values())


def test_another_tenant_learns_nothing_about_a_projects_sharing_rules(
    engine: Engine, owner_engine: Engine, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = team
    with person(engine, t, t.alice, personal=True) as session:
        _create(session, t, "Notes")
    _drain(owner_engine, monkeypatch)
    assert _sharing_rules(owner_engine, t)
    query = text("SELECT * FROM public.lodge_access_sharing_rule_items(:p)")
    with (
        tenant_scope(uuid.uuid4()),
        principal_scope(AccessPrincipal("user", str(t.alice))),
        Session(engine) as session,
    ):
        assert session.execute(query, {"p": t.f.project}).all() == []
    # A session that names no tenant learns nothing either.
    with Session(owner_engine) as session:
        assert session.execute(query, {"p": t.f.project}).all() == []
    with person(engine, t, t.alice) as session:
        assert session.execute(query, {"p": t.f.project}).all()
