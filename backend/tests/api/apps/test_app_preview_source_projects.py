"""The App Workspace preview reads the source projects a published app reads, and no others.

The preview runs as the signed-in person. The publication tells the preview host
which sources it may name (``viewer_source_project_ids``): the approved, live
sources its viewers read, less any project the person may not read or that
belongs to another organization. The reads themselves go to the ordinary
signed-in routes, which check the person again. A public visitor of the same
app reads only the approved sources, and a link from the app's project into a
source is visible only while both ends are readable.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.registry.relationships import create_relationship
from backend.core.utils.datetime import utc_now
from backend.models.project_branches import ProjectBranchChange
from backend.models.workspaces.app_publication_sources import (
    SOURCE_APPROVED,
    PublicationSourceProject,
)
from backend.modules.permissions.members import add_member
from backend.tests.api.access.oauth_mcp_support import make_project, make_user, session_headers
from backend.tests.api.apps.test_public_app_source_projects import World, _page, world
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import add_type
from backend.tests.support.main_membership import create_branch

pytestmark = pytest.mark.integration

__all__ = ["world"]
_MISSING = {"detail": "Not found"}


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


def _preview_sources(world: World, headers: dict[str, str] | None = None) -> list[str] | None:
    response = world.client.get(world.publication_url, headers=headers or world.headers)
    assert response.status_code == 200, response.text
    publication = response.json()["publication"]
    return None if publication is None else publication["viewer_source_project_ids"]


def _signed_in_page(world: World, headers: dict[str, str], project: uuid.UUID) -> Any:
    return world.client.get(
        "/api/ontology/entities/page",
        params={"view": "summary", "limit": 50, "project_id": str(project)},
        headers=headers,
    )


def _home_member(world: World, role: str = "viewer") -> tuple[Any, dict[str, str]]:
    person = make_user(world.session)
    add_member(world.session, project_id=world.home.id, user_id=person.id, role=role)
    world.session.commit()
    return person, {**session_headers(person), "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}


def test_the_preview_reads_a_source_only_once_its_owners_approve_it(
    world: World, visitor: TestClient
) -> None:
    # Unpublished: no publication, so the preview reads its own project only.
    assert _preview_sources(world) is None
    published = world.publish([world.source.id])
    assert published.status_code == 200, published.text
    assert published.json()["publication"]["viewer_source_project_ids"] == []
    assert _preview_sources(world) == []

    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    assert _preview_sources(world) == [str(world.source.id)]
    # The read the preview sends is the ordinary signed-in read of the source.
    page = _signed_in_page(world, world.headers, world.source.id)
    assert page.status_code == 200, page.text
    assert {row["canonical_name"] for row in page.json()["items"]} == {"Source Person"}

    assert world.decide("revoke", world.source, request["id"]).status_code == 200
    assert _preview_sources(world) == []


def test_a_project_nobody_declared_is_never_a_preview_source(world: World) -> None:
    _approved_publication(world)
    # The publisher reads ``other`` too, as a tenant administrator; it is still not listed.
    assert _signed_in_page(world, world.headers, world.other.id).status_code == 200
    assert str(world.other.id) not in _preview_sources(world)


def test_the_preview_lists_only_sources_the_person_reads(world: World) -> None:
    _approved_publication(world)
    person, headers = _home_member(world)
    # The person may open the app but cannot read the source: it is not theirs to read.
    assert _preview_sources(world, headers) == []
    refused = _signed_in_page(world, headers, world.source.id)
    assert refused.status_code in (403, 404), refused.text

    add_member(world.session, project_id=world.source.id, user_id=person.id, role="viewer")
    world.session.commit()
    assert _preview_sources(world, headers) == [str(world.source.id)]
    page = _signed_in_page(world, headers, world.source.id)
    assert page.status_code == 200, page.text


def test_a_source_of_another_organization_is_never_a_preview_source(
    world: World, db_session: Session
) -> None:
    publication = _approved_publication(world)
    outsider = make_user(db_session, tenant_id=None)
    foreign = make_project(db_session, outsider, tenant_id=None)
    # Written as the schema owner: declaring it through the API is refused (422).
    db_session.add(
        PublicationSourceProject(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            publication_id=uuid.UUID(publication),
            source_project_id=foreign.id,
            status=SOURCE_APPROVED,
            added_by=world.admin.id,
            approved_by=world.admin.id,
            approved_at=utc_now(),
        )
    )
    db_session.commit()
    assert _preview_sources(world) == [str(world.source.id)]


def test_a_public_visitor_reads_only_the_approved_sources(
    world: World, visitor: TestClient
) -> None:
    published = world.publish([world.source.id])
    token = published.json()["publication"]["token"]
    pending = _page(visitor, token, project_id=str(world.source.id))
    assert (pending.status_code, pending.json()) == (404, _MISSING)

    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    source = _page(visitor, token, project_id=str(world.source.id))
    assert source.status_code == 200, source.text
    assert {row["canonical_name"] for row in source.json()["items"]} == {"Source Person"}
    undeclared = _page(visitor, token, project_id=str(world.other.id))
    assert (undeclared.status_code, undeclared.json()) == (404, _MISSING)


def test_a_link_into_a_source_shows_only_while_both_ends_are_readable(
    world: World, visitor: TestClient, db_session: Session
) -> None:
    home_person = world.entities[world.home.id]
    source_person = world.entities[world.source.id]
    add_type(db_session, world.home, name="scouts", to_project=world.source, to_type="person")
    db_session.commit()
    create_relationship(
        db_session,
        world.home.id,
        home_person.id,
        source_person.id,
        "scouts",
        projection_envelope=projection_envelope(db_session, world.home),
    )
    db_session.commit()
    published = world.publish([world.source.id])
    token = published.json()["publication"]["token"]

    def targets(response: Any) -> set[str]:
        assert response.status_code == 200, response.text
        return {row["to_entity_id"] for row in response.json()["relationships"]}

    # A visitor of the app, while the source is not approved: the link stays hidden.
    public = f"/api/public-apps/{token}/ontology/entities/{home_person.id}/relationships"
    assert str(source_person.id) not in targets(visitor.get(public))

    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    # In the preview, a person who reads only the app's project does not see the
    # link; once they read the source too, they do.
    person, headers = _home_member(world)
    signed_in = f"/api/ontology/entities/{home_person.id}/relationships"
    params = {"project_id": str(world.home.id)}
    assert str(source_person.id) not in targets(
        world.client.get(signed_in, params=params, headers=headers)
    )
    add_member(world.session, project_id=world.source.id, user_id=person.id, role="viewer")
    world.session.commit()
    assert _preview_sources(world, headers) == [str(world.source.id)]
    assert str(source_person.id) in targets(
        world.client.get(signed_in, params=params, headers=headers)
    )


def test_a_branch_of_the_app_reads_the_sources_of_the_app_it_branches(world: World) -> None:
    """A branch copy has no publication of its own; it reads with its Main app's sources."""
    _approved_publication(world)
    request = world.pending_request(world.source)
    branch = create_branch(world.session, world.home, f"Touchpoints {uuid.uuid4().hex[:6]}")
    world.session.commit()
    on_branch = {**world.headers, "X-Lodge-Branch-Id": str(branch.id)}
    # The first edit on the branch forks the app into a working copy.
    edited = world.client.patch(
        f"/api/app-workspaces/{world.workspace['id']}",
        json={"expected_revision": world.workspace["revision"], "description": "Branch edit"},
        headers=on_branch,
    )
    assert edited.status_code == 200, edited.text
    copy_id = str(
        world.session.exec(
            select(ProjectBranchChange.resource_id)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == "app_workspace")
            .where(ProjectBranchChange.logical_resource_id == uuid.UUID(world.workspace["id"]))
            .execution_options(include_all_project_branches=True)
        ).one()
    )
    assert copy_id != world.workspace["id"]

    def branch_sources(workspace_id: str) -> list[str] | None:
        response = world.client.get(
            f"/api/app-workspaces/{workspace_id}/publication", headers=on_branch
        )
        assert response.status_code == 200, response.text
        state = response.json()
        # Publishing stays a Main decision: the branch sees, never manages.
        assert state["can_manage"] is False
        assert state["publication"]["token"] is None
        return state["publication"]["viewer_source_project_ids"]

    # Asked by the app's stable id or by the copy's own id, the branch reads the
    # Main app's approved sources.
    assert branch_sources(world.workspace["id"]) == [str(world.source.id)]
    assert branch_sources(copy_id) == [str(world.source.id)]
    # A revocation reaches the branch exactly as it reaches Main.
    assert world.decide("revoke", world.source, request["id"]).status_code == 200
    assert branch_sources(copy_id) == []
    assert _preview_sources(world) == []


def _approved_publication(world: World) -> str:
    published = world.publish([world.source.id])
    assert published.status_code == 200, published.text
    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    return published.json()["publication"]["id"]
