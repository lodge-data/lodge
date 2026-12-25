"""The app template HTTP surface: capabilities, Main-only writes and atomic installs.

Publishing needs ``project.settings.write``, ``everyone`` a system
administrator. Installing needs ``app.write`` plus the create authority of
every kind the install creates, runs on Main only, and leaves nothing behind
when any create path refuses.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.app_templates import AppTemplateInstall
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.api.apps.test_library_my_files_api import _authenticate, _flush_placement
from backend.tests.support.app_template_world import (
    BUILDER_BINDINGS,
    TEMPLATE_NAME,
    build_builder_target,
    build_template_content,
)
from backend.tests.support.definition_copy_world import Org

pytestmark = pytest.mark.integration

PUBLISH = {"name": TEMPLATE_NAME, "description": "Deals.", "visibility": "organization"}
INSTALL = {"entity_types": BUILDER_BINDINGS[0], "relationship_types": BUILDER_BINDINGS[1]}


@pytest.fixture
def template_project(db_session: Session, project: Project, admin_user: User) -> Project:
    build_template_content(db_session, Org(project.tenant_id, admin_user, project))
    db_session.commit()
    return project


@pytest.fixture
def target_project(db_session: Session, project: Project, admin_user: User) -> Project:
    target = Project(
        name="Builder project", description="", owner_id=admin_user.id, tenant_id=project.tenant_id
    )
    db_session.add(target)
    db_session.flush()
    build_builder_target(db_session, Org(project.tenant_id, admin_user, target))
    db_session.commit()
    return target


def add_member(session: Session, project: Project, user: User, role: str) -> None:
    user.tenant_id = project.tenant_id
    session.add(user)
    session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=user.id,
            role_id=role_id_for_key(session, key=role, tenant_id=project.tenant_id),
        )
    )
    session.commit()


def publish(client: TestClient, project: Project, **overrides: Any) -> Any:
    return client.post(f"/api/projects/{project.id}/app-template", json={**PUBLISH, **overrides})


def install_url(target: Project, template_id: str) -> str:
    return f"/api/projects/{target.id}/app-templates/{template_id}/install"


def target_rows(session: Session, model: Any, target: Project) -> list[Any]:
    session.expire_all()
    return list(session.exec(select(model).where(model.project_id == target.id)).all())


def test_publish_list_install_and_unpublish(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
) -> None:
    published = publish(admin_client, template_project)
    assert published.status_code == 200, published.text
    card = published.json()
    assert card["name"] == TEMPLATE_NAME
    assert card["visibility"] == "organization"
    fetched = admin_client.get(f"/api/projects/{template_project.id}/app-template")
    assert fetched.json() == card

    listing = admin_client.get("/api/app-templates", params={"project_id": str(target_project.id)})
    assert listing.status_code == 200, listing.text
    (entry,) = listing.json()["templates"]
    assert entry["id"] == card["id"]
    suggestions = {item["name"]: item["suggestion"] for item in entry["entity_types"]}
    assert suggestions == {"deal": "builder_candidate", "person": None, "touch": "builder_touch"}

    installed = admin_client.post(install_url(target_project, card["id"]), json=INSTALL)
    assert installed.status_code == 201, installed.text
    body = installed.json()
    assert set(body) == {"install_id", "app_workspace_id", "created", "needs_fit", "fit_prompt"}
    assert body["created"]["operation_types"] == 2
    assert [item["name"] for item in body["needs_fit"]] == ["summarize"]
    (app,) = target_rows(db_session, AppWorkspace, target_project)
    assert str(app.id) == body["app_workspace_id"]
    (record,) = target_rows(db_session, AppTemplateInstall, target_project)
    assert str(record.id) == body["install_id"]

    removed = admin_client.delete(f"/api/projects/{template_project.id}/app-template")
    assert removed.status_code == 204
    assert admin_client.get(f"/api/projects/{template_project.id}/app-template").status_code == 404
    again = admin_client.post(install_url(target_project, card["id"]), json=INSTALL)
    assert again.status_code == 404
    # Unpublishing leaves the earlier install alone.
    assert target_rows(db_session, AppTemplateInstall, target_project) == [record]


def test_everyone_visibility_needs_a_system_administrator(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    template_project: Project,
) -> None:
    add_member(db_session, template_project, normal_user, "admin")
    refused = publish(user_client, template_project, visibility="everyone")
    assert refused.status_code == 403
    assert "system administrator" in refused.json()["detail"]
    allowed = publish(user_client, template_project)
    assert allowed.status_code == 200, allowed.text


def test_a_viewer_can_read_but_not_publish_or_install(
    admin_client: TestClient,
    db_session: Session,
    normal_user: User,
    template_project: Project,
    target_project: Project,
) -> None:
    template_id = publish(admin_client, template_project).json()["id"]
    add_member(db_session, template_project, normal_user, "viewer")
    add_member(db_session, target_project, normal_user, "viewer")
    viewer = {"Authorization": _bearer(normal_user)}
    card_url = f"/api/projects/{template_project.id}/app-template"

    assert admin_client.get(card_url, headers=viewer).status_code == 200
    assert admin_client.post(card_url, json=PUBLISH, headers=viewer).status_code in (403, 404)
    assert admin_client.delete(card_url, headers=viewer).status_code in (403, 404)
    refused = admin_client.post(
        install_url(target_project, template_id), json=INSTALL, headers=viewer
    )
    assert refused.status_code in (403, 404)
    assert target_rows(db_session, OntologyOperationTypeDefinition, target_project) == []


def test_install_needs_the_create_authority_of_every_kind_it_creates(
    admin_client: TestClient,
    db_session: Session,
    normal_user: User,
    template_project: Project,
    target_project: Project,
) -> None:
    template_id = publish(admin_client, template_project).json()["id"]
    add_member(db_session, target_project, normal_user, "editor")

    refused = admin_client.post(
        install_url(target_project, template_id),
        json=INSTALL,
        headers={"Authorization": _bearer(normal_user)},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == (
        "Installing this template creates functions, which requires the "
        "tenant.ontology.manage capability."
    )
    assert target_rows(db_session, OntologyOperationTypeDefinition, target_project) == []
    assert target_rows(db_session, AppWorkspace, target_project) == []


def test_publishing_and_installing_refuse_a_branch(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
) -> None:
    template_id = publish(admin_client, template_project).json()["id"]
    branches = {}
    for owner in (template_project, target_project):
        branch = ProjectBranch(project_id=owner.id, tenant_id=owner.tenant_id, name="Draft")
        db_session.add(branch)
        db_session.commit()
        branches[owner.id] = {"X-Lodge-Branch-Id": str(branch.id)}

    on_branch = admin_client.post(
        install_url(target_project, template_id), json=INSTALL, headers=branches[target_project.id]
    )
    assert on_branch.status_code == 409
    assert "Select Main" in on_branch.json()["detail"]
    republish = admin_client.post(
        f"/api/projects/{template_project.id}/app-template",
        json=PUBLISH,
        headers=branches[template_project.id],
    )
    assert republish.status_code == 409
    assert target_rows(db_session, OntologyOperationTypeDefinition, target_project) == []


def test_a_refused_create_rolls_back_the_whole_install(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    template_id = publish(admin_client, template_project).json()["id"]

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise ValueError("the app source is not valid")

    monkeypatch.setattr("backend.modules.app_templates.install.create_app_from", refuse)
    refused = admin_client.post(install_url(target_project, template_id), json=INSTALL)
    assert refused.status_code == 400
    assert refused.json()["detail"] == (
        "Installing app 'Deal board' was refused: the app source is not valid"
    )
    for model in (
        OntologyOperationTypeDefinition,
        OperationalRule,
        ManagedPipelineDefinition,
        AppWorkspace,
        AppTemplateInstall,
    ):
        assert target_rows(db_session, model, target_project) == [], model


def test_an_unknown_template_is_not_found(
    admin_client: TestClient, target_project: Project
) -> None:
    missing = admin_client.post(install_url(target_project, str(uuid.uuid4())), json=INSTALL)
    assert missing.status_code == 404


def _bearer(user: User) -> str:
    import backend.core.auth.tokens as tokens

    return f"Bearer {tokens.issue_token_pair(user).access_token}"


def _library(project: Project) -> str:
    return f"/api/projects/{project.id}/library"


def _child_ids(client: TestClient, project: Project, folder: str) -> list[str]:
    listed = client.get(f"{_library(project)}/folders/{folder}/children")
    assert listed.status_code == 200, listed.text
    return [item["id"] for item in listed.json()["items"]]


def test_install_places_the_app_in_the_folder_being_browsed(
    client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
    admin_user: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    card = publish(client, template_project).json()
    # The fixture's template assets are still pending placement in this
    # uncommitted test transaction. Settle them as their own commit would.
    _flush_placement(db_session, template_project, admin_user)
    root = client.get(f"{_library(target_project)}/folders/root").json()["id"]
    installed = client.post(
        install_url(target_project, card["id"]),
        json=INSTALL,
        headers={"X-Lodge-Library-Folder": root},
    )
    assert installed.status_code == 201, installed.text
    _flush_placement(db_session, target_project, admin_user, root)
    assert installed.json()["app_workspace_id"] in _child_ids(client, target_project, root)


def test_install_without_a_folder_lands_in_the_installers_my_files(
    client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
    admin_user: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    card = publish(client, template_project).json()
    installed = client.post(install_url(target_project, card["id"]), json=INSTALL)
    assert installed.status_code == 201, installed.text
    _flush_placement(db_session, target_project, admin_user)
    app_id = installed.json()["app_workspace_id"]
    mine = client.get(f"{_library(target_project)}/my-files").json()["id"]
    assert app_id in _child_ids(client, target_project, mine)
    assert app_id not in _child_ids(client, target_project, "root")


def test_review_publish_two_apps_independently(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
    admin_user: User,
) -> None:
    from backend.modules.app_workspaces.service import create_app_workspace

    first = db_session.exec(
        select(AppWorkspace).where(AppWorkspace.project_id == template_project.id)
    ).one()
    other = create_app_workspace(
        db_session,
        project_id=template_project.id,
        tenant_id=template_project.tenant_id,
        actor_id=admin_user.id,
        name="Independent app",
    )
    db_session.commit()
    path = f"/api/projects/{template_project.id}/app-template"
    cards = []
    for app in (first, other):
        body = {"app_id": str(app.id)}
        review = admin_client.post(path + "/review", json=body)
        assert review.status_code == 200, review.text
        package = review.json()
        included = {item["name"] for item in package["items"] if item["reason"]}
        if app == first:
            assert {"log_touch", "set_follow_up", "deal_touch", "deal", "touch"} <= included
            assert "Open deal digest" not in included
        else:
            assert not included
        assert not package["problems"]
        refused = publish(admin_client, template_project, **body, reviewed_snapshot="stale")
        assert refused.status_code == 400
        saved = publish(
            admin_client,
            template_project,
            **body,
            name=app.name,
            reviewed_snapshot=package["digest"],
        )
        assert saved.status_code == 200, saved.text
        cards.append(saved.json()["id"])
    assert cards[0] != cards[1]
    from backend.tests.integration.apps.test_app_templates_screenshots import PNG

    uploaded = admin_client.post(
        path + "/screenshots",
        params={"app_id": str(first.id)},
        content=PNG,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 201, uploaded.text
    shot = uploaded.json()["id"]
    for index, expected in enumerate((200, 404)):
        image = admin_client.get(
            f"/api/app-templates/{cards[index]}/screenshots/{shot}",
            params={"project_id": str(target_project.id)},
        )
        assert image.status_code == expected
    extra = next(item["id"] for item in package["items"] if item["name"] == "Open deal digest")
    manual = admin_client.post(
        path + "/review", json={"app_id": str(other.id), "additional": [extra]}
    )
    assert manual.status_code == 200
    names = {item["name"] for item in manual.json()["items"] if item["reason"]}
    assert {"Open deal digest", "deal", "deal_touch", "touch"} <= names
    assert "log_touch" not in names
    assert admin_client.delete(path, params={"app_id": str(first.id)}).status_code == 204
    listed = admin_client.get("/api/app-templates", params={"project_id": str(target_project.id)})
    assert [item["id"] for item in listed.json()["templates"]] == [cards[1]]
    installed = admin_client.post(
        install_url(target_project, cards[1]), json={"entity_types": {}, "relationship_types": {}}
    )
    assert installed.status_code == 201, installed.text
    assert installed.json()["created"] == {"apps": 1}
