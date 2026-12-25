"""Tests for ``POST /api/projects/{pid}/tags/labels/delete``."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.assets.tags import AssetTag
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("seed_tag_assets")]


def _tag(
    admin_client: TestClient,
    *,
    project: Project,
    asset_kind: str,
    asset_id: str,
    label: str,
) -> None:
    res = admin_client.post(
        f"/api/projects/{project.id}/tags",
        json={
            "asset_kind": asset_kind,
            "asset_id": asset_id,
            "label": label,
        },
    )
    assert res.status_code == 201, res.text


class TestBulkLabelDelete:
    def test_deletes_every_instance_in_project(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Three assets carry "retired"; one carries "active".
        # Bulk-delete drops only "retired" rows.
        a, b, c, d = (str(uuid.uuid4()) for _ in range(4))
        for aid in (a, b, c):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=aid,
                label="retired",
            )
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=d,
            label="active",
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "retired"},
        )
        assert res.status_code == 200
        assert res.json() == {"deleted_count": 3}
        # "retired" rows gone; "active" preserved.
        remaining = list(
            db_session.scalars(select(AssetTag).where(AssetTag.project_id == project.id))
        )
        assert {r.label for r in remaining} == {"active"}

    def test_idempotent_on_unknown_label(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "never-existed"},
        )
        assert res.status_code == 200
        assert res.json() == {"deleted_count": 0}

    def test_re_run_after_delete_returns_zero(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        a = str(uuid.uuid4())
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label="x",
        )
        first = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "x"},
        )
        assert first.json() == {"deleted_count": 1}
        second = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "x"},
        )
        assert second.status_code == 200
        assert second.json() == {"deleted_count": 0}

    def test_validation_empty_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": ""},
        )
        assert res.status_code == 422

    def test_validation_too_long_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "x" * 129},
        )
        assert res.status_code == 422

    def test_label_with_url_unsafe_chars_round_trips(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Body-based design lets labels with spaces/slashes/etc.
        # round-trip without percent-encoding hacks.
        a = str(uuid.uuid4())
        spicy = "Q4 / draft (revised)"
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label=spicy,
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": spicy},
        )
        assert res.status_code == 200
        assert res.json() == {"deleted_count": 1}

    def test_project_isolation(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Bulk-delete in project A must not touch project B's
        # rows with the same label.
        from backend.models.projects.projects import Project as ProjectModel

        other = ProjectModel(
            id=uuid.uuid4(),
            name="other-bulk-del",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=str(uuid.uuid4()),
            label="shared",
        )
        # Tag in other project.
        res = admin_client.post(
            f"/api/projects/{other.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "shared",
            },
        )
        assert res.status_code == 201
        # Delete in project — only project's row should disappear.
        del_res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "shared"},
        )
        assert del_res.json() == {"deleted_count": 1}
        # Other project still has its tag.
        other_remaining = list(
            db_session.scalars(select(AssetTag).where(AssetTag.project_id == other.id))
        )
        assert len(other_remaining) == 1
        assert other_remaining[0].label == "shared"


class TestAuditEmit:
    def test_domain_event_emitted_with_count(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        for _ in range(3):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=str(uuid.uuid4()),
                label="bulk-delete-probe",
            )
        before = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_deleted")
            )
        )
        admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "bulk-delete-probe"},
        )
        after = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_deleted")
            )
        )
        assert len(after) == len(before) + 1
        evt = after[-1]
        assert evt.payload["label"] == "bulk-delete-probe"
        assert evt.payload["deleted_count"] == 3
        assert evt.project_id == project.id

    def test_zero_delete_still_emits_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Deletion of a non-existent label STILL emits the audit
        # event so the operator's intent is recorded — matches the
        # rename endpoint's "audit-on-zero" posture.
        before = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_deleted")
            )
        )
        admin_client.post(
            f"/api/projects/{project.id}/tags/labels/delete",
            json={"label": "never-existed"},
        )
        after = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_deleted")
            )
        )
        assert len(after) == len(before) + 1
        assert after[-1].payload["deleted_count"] == 0
