"""Tests for ``GET /api/projects/{pid}/tags/labels/counts``."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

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


class TestLabelCounts:
    def test_empty_project_returns_empty_list(
        self, admin_client: TestClient, project: Project
    ) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/tags/labels/counts")
        assert res.status_code == 200
        assert res.json() == []

    def test_counts_distinct_assets_per_label(
        self, admin_client: TestClient, project: Project
    ) -> None:
        # 3 distinct assets carry "urgent"; 1 carries "draft".
        a, b, c = (str(uuid.uuid4()) for _ in range(3))
        for aid in (a, b, c):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=aid,
                label="urgent",
            )
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label="draft",
        )
        res = admin_client.get(f"/api/projects/{project.id}/tags/labels/counts")
        assert res.status_code == 200
        rows = res.json()
        by_label = {r["label"]: r["count"] for r in rows}
        assert by_label == {"urgent": 3, "draft": 1}

    def test_ordered_by_count_desc_then_label_asc(
        self, admin_client: TestClient, project: Project
    ) -> None:
        # Three labels, one with 2 assets, two tied at 1. Count
        # DESC for primary order; alphabetical for the tied pair.
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        # zeta gets 2 assets.
        for aid in (a, b):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=aid,
                label="zeta",
            )
        # alpha + bravo each get 1.
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label="alpha",
        )
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=b,
            label="bravo",
        )
        res = admin_client.get(f"/api/projects/{project.id}/tags/labels/counts")
        labels = [r["label"] for r in res.json()]
        # zeta first (count=2). alpha before bravo on the tie.
        assert labels == ["zeta", "alpha", "bravo"]

    def test_response_shape_pin(self, admin_client: TestClient, project: Project) -> None:
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=str(uuid.uuid4()),
            label="x",
        )
        res = admin_client.get(f"/api/projects/{project.id}/tags/labels/counts")
        rows = res.json()
        assert rows[0].keys() == {"label", "count"}
        assert isinstance(rows[0]["count"], int)
        assert isinstance(rows[0]["label"], str)

    def test_limit_param_caps_response(self, admin_client: TestClient, project: Project) -> None:
        # Create 5 distinct labels; limit=3 caps to top-3.
        for label in ("a", "b", "c", "d", "e"):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=str(uuid.uuid4()),
                label=label,
            )
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/counts",
            params={"limit": 3},
        )
        assert len(res.json()) == 3

    def test_limit_bounds_validate(self, admin_client: TestClient, project: Project) -> None:
        # ge=1 / le=2000 bounds — fuzz inputs reject before SQL.
        too_low = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/counts",
            params={"limit": 0},
        )
        assert too_low.status_code == 422
        too_high = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/counts",
            params={"limit": 2001},
        )
        assert too_high.status_code == 422

    def test_project_isolation(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Create a second project, tag with same label there.
        # The first project's counts must not include the second's
        # rows.
        from backend.models.projects.projects import Project as ProjectModel

        other = ProjectModel(
            id=uuid.uuid4(),
            name="other-counts",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        # 2 assets in `project` carry "shared".
        for _ in range(2):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=str(uuid.uuid4()),
                label="shared",
            )
        # 5 assets in `other` carry "shared".
        for _ in range(5):
            res = admin_client.post(
                f"/api/projects/{other.id}/tags",
                json={
                    "asset_kind": "document",
                    "asset_id": str(uuid.uuid4()),
                    "label": "shared",
                },
            )
            assert res.status_code == 201
        # First project sees only its own count.
        res = admin_client.get(f"/api/projects/{project.id}/tags/labels/counts")
        assert res.status_code == 200
        by_label = {r["label"]: r["count"] for r in res.json()}
        assert by_label == {"shared": 2}
        # Symmetric: other project sees only its own.
        res_other = admin_client.get(f"/api/projects/{other.id}/tags/labels/counts")
        by_other = {r["label"]: r["count"] for r in res_other.json()}
        assert by_other == {"shared": 5}

    def test_unauthorized_caller_404(self, user_client: TestClient, project: Project) -> None:
        # verify_project_access 404s a non-owner non-admin.
        res = user_client.get(f"/api/projects/{project.id}/tags/labels/counts")
        assert res.status_code == 404
