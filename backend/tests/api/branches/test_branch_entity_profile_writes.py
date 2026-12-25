"""Editing a Main-owned entity's profile from inside a branch forks it.

Production symptom: ``PATCH /api/ontology/entities/{id}/profile`` with
``X-Lodge-Branch-Id`` answered a bare 500 for an existing person on a
"name-fix" branch. The route fetched the Main row by primary key and assigned
its properties in place, which the branch mutation guard refuses. These tests
drive the real route the MCP server replays, with a session token and with an
API key, and pin the fork semantics: the first edit creates one branch working
copy, the second edit lands on the same copy, Main is untouched, and an edit
without the header still edits Main.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_MAIN_PROPERTIES = {"given_name": "Elsa", "family_name": "Shelby", "middle_name": "C."}


def _main_person(session: Session, project: Project) -> Entity:
    envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "person-1", "identity": {"id": "person-1"}},
        trigger_kind="api_test",
        projector_id="api_entity_projector",
        write_scope=f"api:{project.id}",
        stage_statuses={"entity_projection": {"status": "running"}},
    )[1]
    entity = create_entity(
        session,
        project.id,
        "person",
        "Elsa Shelby",
        dict(_MAIN_PROPERTIES),
        projection_envelope=envelope,
    )
    session.commit()
    session.refresh(entity)
    return entity


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"name-fix-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _api_key_headers(session: Session, owner: User, project: Project) -> dict[str, str]:
    from backend.modules.api_keys.service import issue_api_key

    issued = issue_api_key(
        session,
        name=f"mcp-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=[project.id],
        scopes=["read:entities", "write:entities"],
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}


def _working_copy(session: Session, branch: ProjectBranch, logical_id: uuid.UUID) -> Entity:
    with selected_branch_scope(branch.id):
        row = visible_scoped_row_or_none(session, Entity, logical_id)
    assert row is not None
    return row


def _entity_changes(session: Session, branch: ProjectBranch, logical_id: uuid.UUID) -> int:
    return len(
        session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == "entity")
            .where(ProjectBranchChange.logical_resource_id == logical_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _patch(client: TestClient, entity_id: uuid.UUID, properties: dict, headers: dict[str, str]):
    return client.patch(
        f"/api/ontology/entities/{entity_id}/profile",
        json={"properties": properties},
        headers=headers,
    )


@pytest.mark.parametrize("auth", ["session", "api_key"])
def test_profile_edits_on_a_branch_fork_the_main_entity_once(
    auth: str,
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
) -> None:
    entity = _main_person(db_session, project)
    branch = _branch(db_session, project)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    if auth == "api_key":
        headers.update(_api_key_headers(db_session, admin_user, project))

    first = _patch(
        admin_client,
        entity.id,
        {"family_name": "Shaffer", "given_name": "Elsa", "middle_name": "Christine"},
        headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["properties"]["family_name"] == "Shaffer"

    # The caller keeps holding the Main id it read; the second edit must land
    # on the copy the first one created, not fork again or touch Main.
    second = _patch(admin_client, entity.id, {"middle_name": "Christina"}, headers)
    assert second.status_code == 200, second.text
    assert second.json()["properties"]["middle_name"] == "Christina"
    assert second.json()["properties"]["family_name"] == "Shaffer"

    db_session.expire_all()
    assert _entity_changes(db_session, branch, entity.id) == 1
    working = _working_copy(db_session, branch, entity.id)
    assert working.id != entity.id
    assert working.project_branch_id == branch.id
    assert working.properties["family_name"] == "Shaffer"
    assert working.properties["middle_name"] == "Christina"

    main = db_session.get(Entity, entity.id)
    assert main is not None
    assert main.project_branch_id is None
    assert main.properties == _MAIN_PROPERTIES
    main_profile = db_session.exec(
        select(EntityProfile)
        .where(EntityProfile.entity_id == entity.id)
        .execution_options(include_all_project_branches=True)
    ).first()
    assert main_profile is None or not (main_profile.user_overrides or {}).get("properties")

    # Main reads still see the original record.
    on_main = admin_client.get(f"/api/ontology/entities/{entity.id}")
    assert on_main.status_code == 200, on_main.text
    assert on_main.json()["properties"]["family_name"] == "Shelby"
    on_branch = admin_client.get(
        f"/api/ontology/entities/{entity.id}", headers={"X-Lodge-Branch-Id": str(branch.id)}
    )
    assert on_branch.status_code == 200, on_branch.text
    assert on_branch.json()["properties"]["family_name"] == "Shaffer"


def test_profile_edit_by_working_copy_id_reuses_the_copy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _main_person(db_session, project)
    branch = _branch(db_session, project)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}

    first = _patch(admin_client, entity.id, {"family_name": "Shaffer"}, headers)
    assert first.status_code == 200, first.text
    db_session.expire_all()
    working = _working_copy(db_session, branch, entity.id)

    second = _patch(admin_client, working.id, {"given_name": "Em"}, headers)
    assert second.status_code == 200, second.text

    db_session.expire_all()
    assert _entity_changes(db_session, branch, entity.id) == 1
    working = _working_copy(db_session, branch, entity.id)
    assert working.properties["given_name"] == "Em"
    assert working.properties["family_name"] == "Shaffer"
    assert db_session.get(Entity, entity.id).properties == _MAIN_PROPERTIES


def test_profile_edit_without_a_branch_still_edits_main(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _main_person(db_session, project)

    response = _patch(admin_client, entity.id, {"family_name": "Shaffer"}, {})

    assert response.status_code == 200, response.text
    db_session.expire_all()
    main = db_session.get(Entity, entity.id)
    assert main.project_branch_id is None
    assert main.properties["family_name"] == "Shaffer"
