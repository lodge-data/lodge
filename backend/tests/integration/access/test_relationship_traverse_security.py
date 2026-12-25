"""A traversal shows a caller exactly what the relationship reads would show them, and no more.

Every guard here is one the relationship batch or the entity reads already apply:
row-level security over canonical access tuples, configured as the rules engine
writes them. The traversal must apply it to the edge, to BOTH endpoints, to the
start entities, to the frontier it walks on from, and to its truncation flag.
Nobody is exempt by role: an administrator reads a restricted record only with a
grant for it.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.integration.ontology.relationship_traverse_support import (
    add_edge,
    add_entity,
    build_chain,
    edge_ids,
    entity_names,
    traverse,
)
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_record,
)
from backend.tests.support.main_membership import create_branch

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def editor(db_session: Session, project: Project, normal_user: User) -> dict[str, str]:
    """An editor on ``project``: reads the ontology, holds no grant for a restricted record."""

    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()
    return {"Authorization": f"Bearer {_token_for(normal_user)}"}


@pytest.fixture
def keys(db_session: Session, project: Project) -> AthleteKeys:
    return define_dimension(db_session, project, "team", ["staff", "north", "south"])


def _grant(session: Session, keys: AthleteKeys, user: User, *values: str) -> None:
    grant_principal(session, keys, AccessPrincipal("user", str(user.id)), *values)
    session.commit()


def _detach_records(session: Session) -> None:
    """Keep the ids of records the setup session may no longer be able to load."""
    for record in list(session):
        if isinstance(record, Entity | EntityRelationship):
            session.refresh(record)
            session.expunge(record)


def _restrict(session: Session, keys: AthleteKeys, record: Any, value: str = "staff") -> None:
    _detach_records(session)
    if isinstance(record, Entity):
        restrict_entity(session, keys, record.id, value)
    else:
        restrict_record(session, keys, "entity_relationships", record.id, value)
    session.commit()


def _post(client: TestClient, project: Project, starts: list[Any], headers: dict[str, str], **body):
    # The shared client carries the admin bearer from ``admin_client``; an explicit
    # header replaces it for this call.
    return traverse(client, project, starts, headers=headers, **body)


def test_a_restricted_entity_is_not_returned_and_is_not_walked_through(
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    keys: AthleteKeys,
) -> None:
    (a, b, c), (ab, bc) = build_chain(db_session, project, ["A", "B", "C"])
    _restrict(db_session, keys, b)

    body = _post(client, project, [a], editor, max_depth=8).json()

    assert body["edges"] == []
    assert entity_names(body) == ["A"]
    assert "B" not in str(body) and str(ab.id) not in str(body) and str(bc.id) not in str(body)
    assert body["truncated"] is False


def test_a_restricted_start_entity_yields_nothing(
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    keys: AthleteKeys,
) -> None:
    (a, b), _ = build_chain(db_session, project, ["A", "B"])
    _restrict(db_session, keys, a)

    body = _post(client, project, [a], editor).json()

    assert body["start_entity_ids"] == []
    assert body["edges"] == [] and body["entities"] == []


def test_a_granted_caller_sees_the_restricted_entity(
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    normal_user: User,
    keys: AthleteKeys,
) -> None:
    (a, b, c), _ = build_chain(db_session, project, ["A", "B", "C"])
    _restrict(db_session, keys, b)
    _grant(db_session, keys, normal_user, "staff")

    body = _post(client, project, [a], editor, max_depth=8).json()

    assert entity_names(body) == ["A", "B", "C"]


def test_a_restricted_relationship_is_not_returned_and_does_not_lead_the_walk(
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    keys: AthleteKeys,
) -> None:
    (a, b, c), (ab, bc) = build_chain(db_session, project, ["A", "B", "C"])
    _restrict(db_session, keys, ab)

    body = _post(client, project, [a], editor, max_depth=8).json()

    assert body["edges"] == []
    assert entity_names(body) == ["A"]
    assert "B" not in str(body)


def test_a_restricted_entity_is_hidden_from_the_unentitled_and_walked_by_the_entitled(
    admin_client: TestClient,
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    admin_user: User,
    keys: AthleteKeys,
) -> None:
    a = add_entity(db_session, project, "A")
    b = add_entity(db_session, project, "B")
    c = add_entity(db_session, project, "C")
    add_edge(db_session, project, a, b)
    add_edge(db_session, project, b, c)
    db_session.commit()
    _restrict(db_session, keys, b)
    _grant(db_session, keys, admin_user, "staff")

    as_editor = _post(client, project, [a], editor, max_depth=8).json()
    as_admin = traverse(admin_client, project, [a], max_depth=8).json()

    assert as_editor["edges"] == [] and entity_names(as_editor) == ["A"]
    assert "B" not in str(as_editor)
    assert entity_names(as_admin) == ["A", "B", "C"]


def test_a_start_entity_restricted_by_scope_yields_nothing(
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    keys: AthleteKeys,
) -> None:
    a = add_entity(db_session, project, "A")
    b = add_entity(db_session, project, "B")
    add_edge(db_session, project, a, b)
    db_session.commit()
    _restrict(db_session, keys, a, "north")

    body = _post(client, project, [a], editor).json()

    assert body["start_entity_ids"] == [] and body["edges"] == [] and body["entities"] == []


def test_a_restricted_relationship_is_hidden_not_redacted(
    admin_client: TestClient,
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    admin_user: User,
    keys: AthleteKeys,
) -> None:
    a, b = add_entity(db_session, project, "A"), add_entity(db_session, project, "B")
    edge = add_edge(db_session, project, a, b)
    db_session.commit()
    _restrict(db_session, keys, edge)
    _grant(db_session, keys, admin_user, "staff")

    as_editor = _post(client, project, [a], editor).json()
    as_admin = traverse(admin_client, project, [a]).json()

    assert as_editor["edges"] == [] and entity_names(as_editor) == ["A"]
    assert edge_ids(as_admin) == [str(edge.id)]


def test_hidden_edges_neither_fill_the_cap_nor_set_the_truncation_flag(
    client: TestClient,
    editor: dict[str, str],
    db_session: Session,
    project: Project,
    keys: AthleteKeys,
) -> None:
    root = add_entity(db_session, project, "Root")
    visible = [add_entity(db_session, project, f"Open {index}") for index in range(3)]
    hidden = [add_entity(db_session, project, f"Closed {index}") for index in range(5)]
    for child in [*visible, *hidden]:
        add_edge(db_session, project, root, child)
    db_session.commit()
    for child in hidden:
        _restrict(db_session, keys, child)

    exact = _post(client, project, [root], editor, max_edges=3).json()
    short = _post(client, project, [root], editor, max_edges=2).json()

    assert len(exact["edges"]) == 3
    assert exact["truncated"] is False and exact["truncated_reason"] is None
    assert len(short["edges"]) == 2
    assert short["truncated"] is True
    assert not any(name.startswith("Closed") for name in entity_names(exact) + entity_names(short))


def test_a_start_entity_of_another_project_returns_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    (x, y), _ = build_chain(db_session, other, ["Foreign X", "Foreign Y"])
    (a, b), _ = build_chain(db_session, project, ["A", "B"])

    body = traverse(admin_client, project, [x, a]).json()

    assert body["start_entity_ids"] == [str(a.id)]
    assert "Foreign" not in str(body)


def test_an_edge_into_another_project_is_not_walked(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    a = add_entity(db_session, project, "A")
    foreign = add_entity(db_session, other, "Foreign")
    add_edge(db_session, project, a, foreign)
    db_session.commit()

    body = traverse(admin_client, project, [a]).json()

    assert body["edges"] == [] and "Foreign" not in str(body)


def test_a_caller_who_is_not_a_member_is_refused(
    client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    (a, _), _ = build_chain(db_session, project, ["A", "B"])
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}

    response = _post(client, project, [a], headers)

    assert response.status_code in (403, 404), response.text
    assert "B" not in response.text


def test_branch_edges_are_visible_only_on_their_branch(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.core.ontology.branch_scope import project_branch_scope

    (a, b), (ab,) = build_chain(db_session, project, ["A", "B"])
    branch = create_branch(db_session, project, "Draft")
    with project_branch_scope(branch.id):
        c = add_entity(db_session, project, "Branch C", branch_id=branch.id)
        branch_edge_id = str(add_edge(db_session, project, b, c, branch_id=branch.id).id)
        db_session.commit()
    on_main = traverse(admin_client, project, [a], max_depth=8).json()
    on_branch = traverse(
        admin_client, project, [a], max_depth=8, headers={"X-Lodge-Branch-Id": str(branch.id)}
    ).json()

    assert edge_ids(on_main) == [str(ab.id)]
    assert "Branch C" not in str(on_main)
    assert set(edge_ids(on_branch)) == {str(ab.id), branch_edge_id}
    assert entity_names(on_branch) == ["A", "B", "Branch C"]


def test_a_branch_edge_is_not_returned_to_a_caller_on_main_through_the_cache(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.tests.support.read_cache import commit_boundary

    (a, b), _ = build_chain(db_session, project, ["A", "B"])
    branch = create_branch(db_session, project, "Draft")
    with project_branch_scope(branch.id):
        c = add_entity(db_session, project, "Branch C", branch_id=branch.id)
        add_edge(db_session, project, b, c, branch_id=branch.id)
        db_session.commit()
    commit_boundary(db_session)
    branch_headers = {"X-Lodge-Branch-Id": str(branch.id)}

    on_branch = traverse(admin_client, project, [a], max_depth=8, headers=branch_headers)
    on_main = traverse(admin_client, project, [a], max_depth=8)

    assert "Branch C" in on_branch.text
    assert "Branch C" not in on_main.text


@pytest.fixture
def scoped_member(db_session: Session, project: Project, keys: AthleteKeys) -> dict[str, Any]:
    """A member granted the ``north`` region key; each coach is classified by region."""

    user = User(
        tenant_id=project.tenant_id,
        email=f"scoped-{uuid.uuid4().hex[:8]}@example.test",
        display_name="Scoped",
        hashed_password="x",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    add_member(
        db_session, project_id=project.id, user_id=user.id, role="viewer", added_by=project.owner_id
    )
    db_session.commit()
    _grant(db_session, keys, user, "north")

    coaches: list[Entity] = []

    def coach(name: str, region: str) -> Entity:
        coaches.append(add_entity(db_session, project, name, properties={"region": region}))
        return coaches[-1]

    def classify() -> None:
        """Restrict every coach to its region, once the links between them exist."""
        db_session.commit()
        _detach_records(db_session)
        for entity in coaches:
            restrict_entity(db_session, keys, entity.id, entity.properties["region"])
        db_session.commit()

    return {
        "headers": {"Authorization": f"Bearer {_token_for(user)}"},
        "coach": coach,
        "classify": classify,
    }


def test_scope_keys_hide_out_of_scope_endpoints_and_what_lies_behind_them(
    admin_client: TestClient,
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    keys: AthleteKeys,
    scoped_member: dict[str, Any],
) -> None:
    coach = scoped_member["coach"]
    a, b, c, d = (
        coach("Ann", "north"),
        coach("Bea", "south"),
        coach("Cal", "north"),
        coach("Dee", "north"),
    )
    add_edge(db_session, project, a, b)
    add_edge(db_session, project, b, c)
    direct = add_edge(db_session, project, a, d)
    scoped_member["classify"]()
    _grant(db_session, keys, admin_user, "north", "south")

    scoped = _post(client, project, [a], scoped_member["headers"], max_depth=8).json()
    unscoped = traverse(admin_client, project, [a], max_depth=8).json()

    assert edge_ids(scoped) == [str(direct.id)]
    assert entity_names(scoped) == ["Ann", "Dee"]
    assert "Bea" not in str(scoped) and "Cal" not in str(scoped)
    assert set(entity_names(unscoped)) == {"Ann", "Bea", "Cal", "Dee"}


def test_scope_keys_hide_an_out_of_scope_start_entity(
    client: TestClient, db_session: Session, project: Project, scoped_member: dict[str, Any]
) -> None:
    coach = scoped_member["coach"]
    south, north = coach("Bea", "south"), coach("Ann", "north")
    add_edge(db_session, project, south, north)
    scoped_member["classify"]()

    body = _post(client, project, [south], scoped_member["headers"]).json()

    assert body["start_entity_ids"] == [] and body["edges"] == []


def test_an_entity_the_entity_read_model_refuses_is_dropped_before_the_response(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The last check holds even if a walk statement and the entity read model disagree."""

    from backend.api.ontology import relationship_traverse_compute as compute

    (a, b, c), _ = build_chain(db_session, project, ["A", "B", "C"])
    original = compute._visible_rows

    def without_b(*args: Any, **kwargs: Any) -> dict[uuid.UUID, Any]:
        rows = original(*args, **kwargs)
        rows.pop(b.id, None)
        return rows

    monkeypatch.setattr(compute, "_visible_rows", without_b)

    body = traverse(admin_client, project, [a], max_depth=8).json()

    assert body["edges"] == []
    assert entity_names(body) == ["A"]
    assert "B" not in str(body) and "C" not in str(body)
