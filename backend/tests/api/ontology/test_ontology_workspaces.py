"""Ontology workspace CRUD + validation endpoint tests.

The workspace row is thin metadata; the interesting contracts are the
admin gate (the studio replaces an admin-only surface), the soft-archive
delete, the provenance-gated settings write, and the validation report
computing over the workspace's project."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_BASE = "/api/ontology-workspaces"


def _create(admin_client: TestClient, project: Project) -> dict:
    response = admin_client.get(f"{_BASE}/{project.id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_one_project_studio_without_file_creation(
    admin_client: TestClient, project: Project
) -> None:
    row = _create(admin_client, project)
    assert row["name"] == "Data Map"
    assert row["project_id"] == str(project.id)

    listed = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [row["id"]]

    fetched = admin_client.get(f"{_BASE}/{row['id']}")
    assert fetched.status_code == 200

    assert row["id"] == str(project.id)
    assert admin_client.patch(f"{_BASE}/{row['id']}", json={"name": "Studio 2"}).status_code == 422
    assert admin_client.delete(f"{_BASE}/{row['id']}").status_code == 410
    assert (
        admin_client.post(
            _BASE, json={"project_id": str(project.id), "name": "Private"}
        ).status_code
        == 410
    )
    assert admin_client.get(f"{_BASE}/{row['id']}").status_code == 200


def test_non_admin_is_rejected(user_client: TestClient, project: Project) -> None:
    response = user_client.post(
        _BASE,
        json={"project_id": str(project.id), "name": "Data Map"},
    )
    assert response.status_code == 404
    listing = user_client.get(_BASE, params={"project_id": str(project.id)})
    assert listing.status_code == 404


def test_validation_report_endpoint(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    row = _create(admin_client, project)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="orphan",
            display_name="Orphan",
            parent_type="ghost",
        )
    )
    db_session.commit()

    report = admin_client.get(f"{_BASE}/{row['id']}/validation")
    assert report.status_code == 200, report.text
    payload = report.json()
    assert payload["ok"] is False
    assert any(
        issue["code"] == "parent_missing" and issue["subject"] == "orphan"
        for issue in payload["issues"]
    )
    assert payload["counts"]["errors"] >= 1


def test_open_in_chat_seeds_conversation(
    admin_client: TestClient,
    project: Project,
) -> None:
    """The create flow's final hop: seeding a build chat from the studio.

    This exercises the per-kind ladder in backend/api/research/seed.py,
    which the workspace-module contract tests do NOT cover — a kind
    missing there breaks workspace creation in the UI with
    "Unknown workspace kind"."""
    row = _create(admin_client, project)
    opened = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "ontology",
            "workspace_id": row["id"],
            "mode": "build",
        },
    )
    assert opened.status_code == 201, opened.text
    conversation = opened.json()
    assert conversation["project_id"] == str(project.id)
    assert conversation["seeded_workspace_kind"] == "ontology"
    assert conversation["seeded_workspace_id"] == row["id"]


def test_open_in_chat_is_admin_only(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    # Insert directly: admin_client and user_client share one TestClient,
    # so mixing them in a test leaves only the last fixture's token active.
    from backend.models.workspaces.ontology import OntologyWorkspace

    row = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Data Map",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    opened = user_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "ontology",
            "workspace_id": str(row.id),
            "mode": "build",
        },
    )
    assert opened.status_code == 404
