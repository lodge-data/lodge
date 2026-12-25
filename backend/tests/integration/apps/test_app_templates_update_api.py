"""The app template update HTTP surface: listing installs, previewing and applying.

Listing needs ``app.read``; previewing and applying need ``app.write`` on the
installed app and run on Main only. Applying refuses a digest that no longer
matches the update, and writes nothing when it refuses.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import update_type_definition
from backend.tests.integration.apps.test_app_templates_api import (
    INSTALL,
    _bearer,
    add_member,
    install_url,
    publish,
    target_project,
    template_project,
)
from backend.tests.support.app_template_world import props

pytestmark = pytest.mark.integration

__all__ = ["target_project", "template_project"]


def installs_url(project: Project) -> str:
    return f"/api/projects/{project.id}/app-template-installs"


def update_url(project: Project, install_id: str, *, preview: bool = False) -> str:
    suffix = "/preview" if preview else ""
    return f"{installs_url(project)}/{install_id}/update{suffix}"


def add_deal_stage(session: Session, project: Project) -> None:
    with selected_branch_scope(None):
        deal = session.exec(
            select(EntityTypeDefinition)
            .where(EntityTypeDefinition.project_id == project.id)
            .where(EntityTypeDefinition.name == "deal")
        ).one()
        update_type_definition(
            session, type_id=deal.id, properties=[*deal.properties, *props("stage")]
        )
    session.commit()


def installed(client: TestClient, template: Project, target: Project) -> str:
    template_id = publish(client, template).json()["id"]
    response = client.post(install_url(target, template_id), json=INSTALL)
    assert response.status_code == 201, response.text
    return response.json()["install_id"]


def candidate_properties(session: Session, target: Project) -> list[str]:
    session.expire_all()
    candidate = session.exec(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.project_id == target.id)
        .where(EntityTypeDefinition.name == "builder_candidate")
    ).one()
    return [prop["name"] for prop in candidate.properties]


def test_list_preview_and_apply_an_update(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
) -> None:
    install_id = installed(admin_client, template_project, target_project)
    (listed,) = admin_client.get(installs_url(target_project)).json()["installs"]
    assert (listed["id"], listed["version"], listed["update_available"]) == (install_id, 1, False)

    add_deal_stage(db_session, template_project)
    assert publish(admin_client, template_project).json()["version"] == 2
    (listed,) = admin_client.get(installs_url(target_project)).json()["installs"]
    assert (listed["latest_version"], listed["update_available"]) == (2, True)

    preview = admin_client.post(update_url(target_project, install_id, preview=True), json={})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["from_version"], body["to_version"], body["conflicts"]) == (1, 2, 0)
    assert [(item["target"], item["action"]) for item in body["type_changes"]] == [
        ("builder_candidate", "apply")
    ]
    assert "stage" not in candidate_properties(db_session, target_project)

    applied = admin_client.post(
        update_url(target_project, install_id), json={"to_version": 2, "digest": body["digest"]}
    )
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert (result["from_version"], result["to_version"]) == (1, 2)
    assert result["files"]["lodge.template.json"] == "updated"
    assert "stage" in candidate_properties(db_session, target_project)
    (listed,) = admin_client.get(installs_url(target_project)).json()["installs"]
    assert (listed["version"], listed["update_available"]) == (2, False)


def test_a_stale_digest_is_refused_and_writes_nothing(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
) -> None:
    install_id = installed(admin_client, template_project, target_project)
    add_deal_stage(db_session, template_project)
    publish(admin_client, template_project)

    refused = admin_client.post(
        update_url(target_project, install_id), json={"to_version": 2, "digest": "0" * 64}
    )
    assert refused.status_code == 409, refused.text
    assert "Review it again" in refused.json()["detail"]
    assert "stage" not in candidate_properties(db_session, target_project)


def test_a_viewer_lists_installs_but_cannot_preview_or_apply(
    admin_client: TestClient,
    db_session: Session,
    normal_user: User,
    template_project: Project,
    target_project: Project,
) -> None:
    install_id = installed(admin_client, template_project, target_project)
    add_deal_stage(db_session, template_project)
    publish(admin_client, template_project)
    add_member(db_session, target_project, normal_user, "viewer")
    viewer = {"Authorization": _bearer(normal_user)}

    listing = admin_client.get(installs_url(target_project), headers=viewer)
    assert listing.status_code == 200, listing.text
    preview = admin_client.post(
        update_url(target_project, install_id, preview=True), json={}, headers=viewer
    )
    assert preview.status_code in (403, 404)
    applied = admin_client.post(
        update_url(target_project, install_id),
        json={"to_version": 2, "digest": "0" * 64},
        headers=viewer,
    )
    assert applied.status_code in (403, 404)
    assert "stage" not in candidate_properties(db_session, target_project)


def test_updating_refuses_a_branch(
    admin_client: TestClient,
    db_session: Session,
    template_project: Project,
    target_project: Project,
) -> None:
    install_id = installed(admin_client, template_project, target_project)
    add_deal_stage(db_session, template_project)
    publish(admin_client, template_project)
    branch = ProjectBranch(
        project_id=target_project.id, tenant_id=target_project.tenant_id, name="Draft"
    )
    db_session.add(branch)
    db_session.commit()
    on_branch: dict[str, Any] = {"X-Lodge-Branch-Id": str(branch.id)}

    preview = admin_client.post(
        update_url(target_project, install_id, preview=True), json={}, headers=on_branch
    )
    assert preview.status_code == 409
    assert "Select Main" in preview.json()["detail"]


def test_an_unknown_install_is_not_found(admin_client: TestClient, target_project: Project) -> None:
    missing = admin_client.post(
        update_url(target_project, "00000000-0000-0000-0000-000000000001", preview=True), json={}
    )
    assert missing.status_code == 404
