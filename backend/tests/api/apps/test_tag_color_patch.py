"""Tests for ``PATCH /api/tags/{tag_id}``."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.assets.tags import AssetTag
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("seed_tag_assets")]


@pytest.fixture(autouse=True)
def _signed_in_to_the_projects_organization(admin_client: TestClient, project: Project) -> None:
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)


def _create_tag(
    admin_client: TestClient,
    *,
    project: Project,
    asset_kind: str = "document",
    asset_id: str | None = None,
    label: str = "draft",
    color: str | None = None,
) -> dict:
    body: dict[str, object] = {
        "asset_kind": asset_kind,
        "asset_id": asset_id or str(uuid.uuid4()),
        "label": label,
    }
    if color is not None:
        body["color"] = color
    res = admin_client.post(
        f"/api/projects/{project.id}/tags",
        json=body,
    )
    assert res.status_code == 201, res.text
    return res.json()


class TestColorUpdate:
    def test_updates_color_on_existing_tag(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#000000")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "#ff0000"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["id"] == tag["id"]
        assert body["color"] == "#ff0000"
        assert body["changed"] is True
        # DB confirms the row actually changed.
        row = db_session.scalars(select(AssetTag).where(AssetTag.id == uuid.UUID(tag["id"]))).one()
        assert row.color == "#ff0000"

    def test_idempotent_when_color_unchanged(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#abcdef")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "#abcdef"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["color"] == "#abcdef"
        assert body["changed"] is False

    def test_clears_color_when_set_to_null(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#abcdef")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": None},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["color"] is None
        assert body["changed"] is True

    def test_clears_color_via_whitespace(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Symmetric with create endpoint: whitespace coerces to NULL.
        tag = _create_tag(admin_client, project=project, color="#abcdef")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "  "},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["color"] is None
        assert body["changed"] is True

    def test_normalizes_hex_to_lowercase(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Symmetric with create: validator lowercases hex digits.
        tag = _create_tag(admin_client, project=project, color="#000000")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "#ABCDEF"},
        )
        assert res.status_code == 200
        assert res.json()["color"] == "#abcdef"


class TestAntiEnumeration:
    def test_unknown_tag_id_returns_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.patch(
            f"/api/tags/{uuid.uuid4()}",
            json={"color": "#ff0000"},
        )
        assert res.status_code == 404
        # Anti-enumeration regression: response detail must NOT
        # mention "Project" — that would let a caller distinguish
        # missing-tag from no-access via the response body and turn
        # the endpoint into a presence oracle for tag UUIDs.
        body = res.json()
        assert "project" not in body.get("detail", "").lower()


class TestValidation:
    def test_bad_hex_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#000000")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "ff0000"},  # missing #
        )
        assert res.status_code == 422

    def test_non_hex_string_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#000000")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "red"},
        )
        assert res.status_code == 422

    def test_color_too_long_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#000000")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "x" * 33},
        )
        assert res.status_code == 422

    def test_color_field_required(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Empty body must 422 — the single-field PATCH semantics
        # mandate the color key be present even when null.
        tag = _create_tag(admin_client, project=project, color="#000000")
        res = admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={},
        )
        assert res.status_code == 422


class TestAuditEmit:
    def test_domain_event_emitted_on_change(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        tag = _create_tag(admin_client, project=project, color="#000000")
        before = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == "asset.tag.recolored"))
        )
        admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "#ff0000"},
        )
        after = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == "asset.tag.recolored"))
        )
        assert len(after) == len(before) + 1
        evt = after[-1]
        assert evt.payload["label"] == "draft"
        assert evt.payload["old_color"] == "#000000"
        assert evt.payload["new_color"] == "#ff0000"
        assert evt.project_id == project.id

    def test_no_event_on_noop(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Same-color PATCH must NOT emit an audit event — distinct
        # from the bulk-recolor endpoint's "audit-on-zero" posture.
        tag = _create_tag(admin_client, project=project, color="#abcdef")
        before = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == "asset.tag.recolored"))
        )
        admin_client.patch(
            f"/api/tags/{tag['id']}",
            json={"color": "#abcdef"},
        )
        after = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == "asset.tag.recolored"))
        )
        assert len(after) == len(before)
