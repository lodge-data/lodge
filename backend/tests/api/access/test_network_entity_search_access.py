"""Search must not confirm the existence of an entity the caller may not see.

``entity_search_terms`` holds every entity's names. A hidden match must leave
no trace in any of the response's three channels, each tested separately:

1. **Existence.** No row, stub or marker for it.
2. **The count.** ``total`` does not count it.
3. **The page.** It never occupies a ``LIMIT`` slot, so page boundaries cannot
   be bisected to locate it.

The same holds for a published app, where an entity restricted only against
public release (``embed``) is a hidden match for the visitor while signed-in
members still find and count it. The entitled caller is the other half of the
contract: a gate, not a delete.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_VISIBLE = ["Corvid Open One", "Corvid Open Two"]


def _index(session: Session, project: Project, entity: Entity) -> None:
    """Index exactly what the production trigger would: the canonical name."""
    session.execute(
        text(
            """
            INSERT INTO entity_search_terms (
              entity_id, project_id, tenant_id, search_text, term_kind, mention_count
            ) VALUES (:entity_id, :project_id, :tenant_id, :search_text, 'canonical', 0)
            ON CONFLICT DO NOTHING
            """
        ),
        {
            "entity_id": entity.id,
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "search_text": entity.canonical_name,
        },
    )


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    _index(session, project, entity)
    session.expunge(entity)
    return entity


@pytest.fixture
def corpus(db_session: Session, project: Project, normal_user: User, admin_user: User) -> dict:
    """Two open entities and one restricted one, all matching the same needle."""
    for name in _VISIBLE:
        _entity(db_session, project, name)
    hidden = _entity(db_session, project, "Corvid Classified Asset")
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, hidden.id, "staff")
    db_session.commit()
    return {"hidden": hidden, "defined": defined}


def _search(client: TestClient, url: str, **params: Any) -> dict:
    response = client.get(url, params={"q": "Corvid", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _signed_in(client: TestClient, project: Project, **params: Any) -> dict:
    return _search(client, "/api/network/search", project_id=str(project.id), **params)


def _walk(client: TestClient, url: str, **params: Any) -> tuple[list[str], int]:
    """Every name reached by paging one at a time, and the total each page reported."""
    seen: list[str] = []
    totals: set[int] = set()
    offset = 0
    for _ in range(6):
        page = _search(client, url, limit=1, offset=offset, **params)
        totals.add(page["total"])
        assert len(page["results"]) <= 1
        seen.extend(row["canonical_name"] for row in page["results"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            assert len(totals) == 1
            return seen, totals.pop()
        offset = page["next_offset"]
    pytest.fail("paging never reported has_more=False; the boundary went untested")


def test_a_hidden_entity_is_absent_from_results(
    user_client: TestClient, project: Project, corpus: dict
) -> None:
    body = _signed_in(user_client, project)
    assert sorted(row["canonical_name"] for row in body["results"]) == _VISIBLE
    assert "Classified" not in repr(body)


def test_the_total_and_paging_count_only_visible_matches(
    user_client: TestClient, project: Project, corpus: dict
) -> None:
    assert _signed_in(user_client, project)["total"] == 2
    seen, total = _walk(user_client, "/api/network/search", project_id=str(project.id))
    assert sorted(seen) == _VISIBLE
    assert total == 2


def test_a_needle_matching_only_a_hidden_entity_is_indistinguishable_from_no_match(
    user_client: TestClient, project: Project, corpus: dict
) -> None:
    only_hidden = _signed_in(user_client, project, q="Classified")
    no_match = _signed_in(user_client, project, q="Zzzznotathing")
    assert only_hidden == no_match


def test_a_caller_holding_the_key_finds_and_counts_the_entity(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    corpus: dict,
) -> None:
    grant_principal(
        db_session, corpus["defined"], AccessPrincipal("user", str(normal_user.id)), "staff"
    )
    db_session.commit()
    body = _signed_in(user_client, project)
    assert body["total"] == 3
    assert "Corvid Classified Asset" in [row["canonical_name"] for row in body["results"]]


def test_public_search_leaves_out_and_does_not_count_an_embed_restricted_match(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    for name in _VISIBLE:
        _entity(db_session, project, name)
    withheld = _entity(db_session, project, "Corvid Not For Release")
    db_session.commit()
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", withheld.id, "embed", "public")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    public_url = f"/api/public-apps/{token}/network/search"

    public = _search(visitor, public_url)
    assert sorted(row["canonical_name"] for row in public["results"]) == _VISIBLE
    assert public["total"] == 2
    seen, total = _walk(visitor, public_url)
    assert sorted(seen) == _VISIBLE and total == 2
    assert _search(visitor, public_url, q="Release") == _search(visitor, public_url, q="Zzzz")

    member = _signed_in(publisher, project)
    assert member["total"] == 3
    assert "Corvid Not For Release" in [row["canonical_name"] for row in member["results"]]
