"""Tests for ``GET /api/projects/{pid}/tags/labels/color-drift``."""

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
    asset_id: str,
    label: str,
    color: str | None,
) -> None:
    body: dict[str, object] = {
        "asset_kind": "document",
        "asset_id": asset_id,
        "label": label,
    }
    if color is not None:
        body["color"] = color
    res = admin_client.post(
        f"/api/projects/{project.id}/tags",
        json=body,
    )
    assert res.status_code == 201, res.text


class TestColorDriftDetection:
    def test_returns_drift_entries_when_labels_have_multiple_colors(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # "draft" has rows at three different hex values — the
        # textbook drift case the operator surface exists to flag.
        a, b, c = (str(uuid.uuid4()) for _ in range(3))
        _tag(admin_client, project=project, asset_id=a, label="draft", color="#ff0000")
        _tag(admin_client, project=project, asset_id=b, label="draft", color="#ff0000")
        _tag(admin_client, project=project, asset_id=c, label="draft", color="#000000")
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert len(body) == 1
        entry = body[0]
        assert entry["label"] == "draft"
        assert {bucket["color"] for bucket in entry["colors"]} == {"#ff0000", "#000000"}

    def test_per_color_asset_counts_are_correct(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # 3 reds + 2 blacks should report counts 3 and 2.
        for color in ("#ff0000",) * 3 + ("#000000",) * 2:
            _tag(
                admin_client,
                project=project,
                asset_id=str(uuid.uuid4()),
                label="needs-review",
                color=color,
            )
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        counts = {b["color"]: b["asset_count"] for b in body[0]["colors"]}
        assert counts == {"#ff0000": 3, "#000000": 2}

    def test_excludes_labels_with_uniform_color(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Every "active" row at the same color — must NOT appear.
        for _ in range(4):
            _tag(
                admin_client,
                project=project,
                asset_id=str(uuid.uuid4()),
                label="active",
                color="#00ff00",
            )
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        body = res.json()
        assert body == []

    def test_excludes_labels_with_uniform_null(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Every "untyped" row has NULL color — uniform NULL is still
        # uniform, no drift.
        for _ in range(3):
            _tag(
                admin_client,
                project=project,
                asset_id=str(uuid.uuid4()),
                label="untyped",
                color=None,
            )
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        body = res.json()
        assert body == []

    def test_treats_null_vs_hex_as_drift(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # The critical NULL-handling regression: a label with some
        # rows colored and some uncolored IS drift. Naive
        # COUNT(DISTINCT color) ignores NULL and would miss this.
        # The uncolored row goes first: a tag created after the label has a
        # color inherits it, so only rows from before then stay NULL.
        a, b, c = (str(uuid.uuid4()) for _ in range(3))
        _tag(admin_client, project=project, asset_id=c, label="mixed", color=None)
        _tag(admin_client, project=project, asset_id=a, label="mixed", color="#ff0000")
        _tag(admin_client, project=project, asset_id=b, label="mixed", color="#ff0000")
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        assert body[0]["label"] == "mixed"
        colors = {b["color"]: b["asset_count"] for b in body[0]["colors"]}
        assert colors == {"#ff0000": 2, None: 1}

    def test_empty_when_no_tags(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        assert res.json() == []

    def test_separates_multiple_drifting_labels(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Two unrelated labels each carry drift. Both surface;
        # output is sorted by label ASC.
        for color in ("#ff0000", "#000000"):
            _tag(
                admin_client,
                project=project,
                asset_id=str(uuid.uuid4()),
                label="zebra",
                color=color,
            )
        for color in ("#00ff00", "#0000ff"):
            _tag(
                admin_client,
                project=project,
                asset_id=str(uuid.uuid4()),
                label="apple",
                color=color,
            )
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        body = res.json()
        labels = [e["label"] for e in body]
        assert labels == ["apple", "zebra"]

    def test_project_isolation(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Drift in project B must not surface when querying
        # project A.
        from backend.models.projects.projects import Project as ProjectModel

        other = ProjectModel(
            id=uuid.uuid4(),
            name="other-drift",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        # Create drift in OTHER project only.
        for color in ("#ff0000", "#000000"):
            res = admin_client.post(
                f"/api/projects/{other.id}/tags",
                json={
                    "asset_kind": "document",
                    "asset_id": str(uuid.uuid4()),
                    "label": "should-not-leak",
                    "color": color,
                },
            )
            assert res.status_code == 201
        # Query project (no drift, no rows) — must come back empty.
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift",
        )
        assert res.status_code == 200
        assert res.json() == []

    def test_limit_caps_label_count(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # 3 drifting labels; limit=2 truncates by label, not by
        # (label, color) pairs.
        for label in ("alpha", "bravo", "charlie"):
            for color in ("#ff0000", "#000000"):
                _tag(
                    admin_client,
                    project=project,
                    asset_id=str(uuid.uuid4()),
                    label=label,
                    color=color,
                )
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift?limit=2",
        )
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 2
        # Ordered by label ASC, so we get alpha + bravo.
        assert [e["label"] for e in body] == ["alpha", "bravo"]

    def test_invalid_limit_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift?limit=0",
        )
        assert res.status_code == 422
        res = admin_client.get(
            f"/api/projects/{project.id}/tags/labels/color-drift?limit=2001",
        )
        assert res.status_code == 422
