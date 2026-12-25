"""A response is stored only when no caller-dependent rule can apply to it."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.read_cache.fence import capability_class, read_fence
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from backend.tests.conftest import _token_for
from backend.tests.integration.tabular.test_read_cache_page import _get, _names, _seed
from backend.tests.support.guest_access import (
    define_dimension,
    restrict_entity,
    restrict_operation,
)
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def computations(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = EntityVisibility.page

    def counted(self: EntityVisibility, **kwargs: Any):
        calls.append("page")
        return original(self, **kwargs)

    monkeypatch.setattr(EntityVisibility, "page", counted)
    return calls


def _fence(session: Session, project: Project, entity_type: str | None = "player"):
    return read_fence(session, project_id=project.id, entity_type=entity_type)


def test_a_project_with_nothing_caller_dependent_is_invariant(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)

    fence = _fence(db_session, project)

    assert fence.invariant
    assert fence.dependent_reasons == ()


def test_a_read_inside_the_writing_transaction_is_never_stored_or_served(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    """One log row stands for all of a transaction's statements; its own reads skip the cache."""
    _seed_players(db_session, project)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert "uncommitted writes in this transaction" in _fence(db_session, project).dependent_reasons
    assert computations == ["page", "page"]
    assert "etag" not in first.headers and "etag" not in second.headers


def _restrict(db_session: Session, project: Project, *entity_ids: uuid.UUID):
    defined = define_dimension(db_session, project, f"team_{uuid.uuid4().hex[:6]}", ["staff"])
    for entity_id in entity_ids:
        restrict_entity(db_session, defined, entity_id, "staff")
    db_session.commit()
    return defined


def test_a_record_restriction_makes_the_project_dependent_and_reads_are_recomputed(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    players = _seed(db_session, project)
    _restrict(db_session, project, players["Ada"].id)
    commit_boundary(db_session)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert "record access" in _fence(db_session, project).dependent_reasons
    assert computations == ["page", "page"]
    assert "etag" not in first.headers and "etag" not in second.headers


def test_a_protected_property_makes_the_project_dependent(
    db_session: Session, project: Project
) -> None:
    players = _seed(db_session, project)
    defined = define_dimension(db_session, project, "ratings", ["staff"])
    protect_property(db_session, defined, players["Bea"].id, "rating", "staff")
    db_session.commit()

    assert "record access" in _fence(db_session, project).dependent_reasons


def test_an_operation_only_restriction_makes_the_project_dependent(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    players = _seed(db_session, project)
    defined = define_dimension(db_session, project, "analysis", ["analyst"])
    restrict_operation(db_session, defined, "entity", players["Ada"].id, "agent", "analyst")
    db_session.commit()
    commit_boundary(db_session)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert "record access" in _fence(db_session, project).dependent_reasons
    assert computations == ["page", "page"]
    assert "etag" not in first.headers and "etag" not in second.headers


def test_a_restriction_on_a_branch_row_makes_the_project_dependent(
    db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.entities import Entity
    from backend.tests.support.main_membership import create_branch

    branch = create_branch(db_session, project, "Draft")
    with selected_branch_scope(branch.id):
        branch_only = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            canonical_name="Branch only",
            properties={},
            context_summary="",
            project_branch_id=branch.id,
        )
        db_session.add(branch_only)
        db_session.flush()
        branch_only_id = branch_only.id
        db_session.commit()
    _restrict(db_session, project, branch_only_id)

    assert "record access" in _fence(db_session, project).dependent_reasons


def test_a_restriction_added_after_bytes_were_stored_stops_them_being_served(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
) -> None:
    players = _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    before = _get(user_client, project)
    assert "Ada" in _names(before) and "etag" in before.headers

    _restrict(db_session, project, players["Ada"].id)
    after = _get(user_client, project)

    # The viewer holds no key for the restriction: the row the stored bytes
    # carried must not reach them.
    assert "Ada" not in _names(after)
    assert computations == ["page", "page"]


def test_a_protected_value_added_after_bytes_were_stored_stops_them_being_served(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
) -> None:
    players = _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    before = _get(user_client, project)
    assert before.json()["items"][0]["properties"]["rating"] == 0.91

    defined = define_dimension(db_session, project, "ratings", ["staff"])
    protect_property(db_session, defined, players["Ada"].id, "rating", "staff")
    db_session.commit()
    after = _get(user_client, project)

    assert all(row["properties"].get("rating") != 0.91 for row in after.json()["items"])
    assert computations == ["page", "page"]


@pytest.mark.parametrize("entity_type", ["", "  ", None, "player", "coach"])
def test_a_restricted_project_is_never_cached_whatever_the_entity_type_filter_says(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
    entity_type: str | None,
) -> None:
    """Access tuples are project-wide: no type filter makes a restricted project invariant."""
    players = _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    _restrict(db_session, project, *(player.id for player in players.values()))
    commit_boundary(db_session)
    params: dict[str, Any] = {
        "project_id": str(project.id),
        "fields": ["rating", "position"],
        "limit": 100,
    }
    if entity_type is not None:
        params["entity_type"] = entity_type

    def read(user: User | None) -> Any:
        headers = {"Authorization": f"Bearer {_token_for(user)}"} if user else {}
        return admin_client.get("/api/ontology/entities/page", params=params, headers=headers)

    owner = read(None)
    viewer = read(normal_user)
    owner_again = read(None)

    assert "record access" in _fence(db_session, project, entity_type).dependent_reasons
    for response in (owner, viewer, owner_again):
        assert response.status_code == 200
        assert "etag" not in response.headers
    assert computations == ["page", "page", "page"]
    # Neither caller holds the key: the restricted players reach nobody.
    assert viewer.json()["items"] == []


def test_callers_with_and_without_the_sensitive_read_capability_are_separate_entries(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
    read_cache_redis,
) -> None:
    _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    owner_read = _get(admin_client, project)
    viewer_read = _get(admin_client, project, as_user=normal_user)
    viewer_again = _get(admin_client, project, as_user=normal_user)
    owner_again = _get(admin_client, project)

    entries = [key for key in read_cache_redis.keys("*") if b":e:" in key]
    assert len(entries) == 2
    assert owner_read.headers["etag"] != viewer_read.headers["etag"]
    assert viewer_again.content == viewer_read.content
    assert owner_again.content == owner_read.content
    assert computations == ["page", "page"]


def test_the_capability_class_names_only_the_policy_deciding_capabilities() -> None:
    assert capability_class(frozenset({"project.read", "ontology.data.read"})) == (
        "ontology.data.read",
    )
    assert capability_class(
        frozenset({"ontology.sensitive.read", "ontology.data.read", "something.else"})
    ) == ("ontology.data.read", "ontology.sensitive.read")
    assert capability_class(frozenset()) == ()
