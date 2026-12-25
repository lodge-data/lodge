"""Tests for ``POST /api/projects/{pid}/tags/labels/recolor``."""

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
    color: str | None = None,
) -> None:
    body: dict[str, object] = {
        "asset_kind": asset_kind,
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


class TestBulkRecolor:
    def test_sets_color_on_every_instance_in_project(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Three assets all carry "draft" with no color; recolor sets
        # every row to #ff0000.
        a, b, c = (str(uuid.uuid4()) for _ in range(3))
        for aid in (a, b, c):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=aid,
                label="draft",
            )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "draft", "color": "#ff0000"},
        )
        assert res.status_code == 200, res.text
        assert res.json() == {"recolored_count": 3}
        rows = list(
            db_session.scalars(
                select(AssetTag)
                .where(AssetTag.project_id == project.id)
                .where(AssetTag.label == "draft")
            )
        )
        assert {r.color for r in rows} == {"#ff0000"}

    def test_idempotent_when_color_already_matches(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Tag two assets already at #00ff00 — re-running recolor with
        # the same color leaves nothing to update.
        a, b = (str(uuid.uuid4()) for _ in range(2))
        for aid in (a, b):
            _tag(
                admin_client,
                project=project,
                asset_kind="document",
                asset_id=aid,
                label="active",
                color="#00ff00",
            )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "active", "color": "#00ff00"},
        )
        assert res.status_code == 200
        assert res.json() == {"recolored_count": 0}

    def test_partial_match_only_changes_drifting_rows(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Three assets with the SAME label but TWO different colors.
        # Recolor consolidates — only the divergent row gets touched.
        a, b, c = (str(uuid.uuid4()) for _ in range(3))
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label="needs-review",
            color="#ff0000",
        )
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=b,
            label="needs-review",
            color="#ff0000",
        )
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=c,
            label="needs-review",
            color="#000000",
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "needs-review", "color": "#ff0000"},
        )
        assert res.status_code == 200
        assert res.json() == {"recolored_count": 1}

    def test_clears_color_when_set_to_null(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Setting color back to NULL is a valid bulk-clear operation.
        a = str(uuid.uuid4())
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label="x",
            color="#abcdef",
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "x", "color": None},
        )
        assert res.status_code == 200
        assert res.json() == {"recolored_count": 1}
        rows = list(
            db_session.scalars(
                select(AssetTag)
                .where(AssetTag.project_id == project.id)
                .where(AssetTag.label == "x")
            )
        )
        assert all(r.color is None for r in rows)

    def test_clears_color_when_set_to_empty_string(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Symmetric with create: empty string coerces to NULL.
        a = str(uuid.uuid4())
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a,
            label="x",
            color="#abcdef",
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "x", "color": "  "},
        )
        assert res.status_code == 200
        assert res.json() == {"recolored_count": 1}

    def test_unknown_label_returns_zero(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "never-existed", "color": "#ff0000"},
        )
        assert res.status_code == 200
        assert res.json() == {"recolored_count": 0}

    def test_validation_empty_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "", "color": "#ff0000"},
        )
        assert res.status_code == 422

    def test_validation_too_long_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "x" * 129, "color": "#ff0000"},
        )
        assert res.status_code == 422

    def test_validation_bad_hex_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # No hash prefix — a fuzz-test client gets 422 before the SQL.
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "x", "color": "ff0000"},
        )
        assert res.status_code == 422

    def test_validation_color_not_hex_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "x", "color": "red"},
        )
        assert res.status_code == 422

    def test_project_isolation(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Recolor in project A must not touch project B's
        # rows with the same label.
        from backend.models.projects.projects import Project as ProjectModel

        other = ProjectModel(
            id=uuid.uuid4(),
            name="other-recolor",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        # Tag in target project + matching tag in other project, both
        # at the same starting color so the SQL filter cannot rely on
        # any color difference for isolation.
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=str(uuid.uuid4()),
            label="shared",
            color="#000000",
        )
        other_asset_id = str(uuid.uuid4())
        res = admin_client.post(
            f"/api/projects/{other.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": other_asset_id,
                "label": "shared",
                "color": "#000000",
            },
        )
        assert res.status_code == 201
        # Recolor in target project only.
        recolor_res = admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "shared", "color": "#ff0000"},
        )
        assert recolor_res.json() == {"recolored_count": 1}
        # Other project's row still at the original color.
        other_rows = list(
            db_session.scalars(select(AssetTag).where(AssetTag.project_id == other.id))
        )
        assert len(other_rows) == 1
        assert other_rows[0].color == "#000000"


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
                label="recolor-probe",
            )
        before = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_recolored")
            )
        )
        admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "recolor-probe", "color": "#aabbcc"},
        )
        after = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_recolored")
            )
        )
        assert len(after) == len(before) + 1
        evt = after[-1]
        assert evt.payload["label"] == "recolor-probe"
        assert evt.payload["color"] == "#aabbcc"
        assert evt.payload["recolored_count"] == 3
        assert evt.project_id == project.id

    def test_zero_recolor_still_emits_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Recolor with no matching label STILL emits the audit event
        # so the operator's intent is recorded — matches the rename
        # + bulk-delete endpoints' "audit-on-zero" posture.
        before = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_recolored")
            )
        )
        admin_client.post(
            f"/api/projects/{project.id}/tags/labels/recolor",
            json={"label": "never-existed", "color": "#ff0000"},
        )
        after = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "asset.tag.label_recolored")
            )
        )
        assert len(after) == len(before) + 1
        assert after[-1].payload["recolored_count"] == 0


class TestCreateInheritsLabelColor:
    def test_new_tag_without_color_takes_the_labels_color(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        first, second, third = (str(uuid.uuid4()) for _ in range(3))
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=first,
            label="ontology",
            color="#16a34a",
        )
        _tag(
            admin_client,
            project=project,
            asset_kind="datatable",
            asset_id=second,
            label="ontology",
        )
        # An explicit color still wins over the label's existing one.
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=third,
            label="ontology",
            color="#dc2626",
        )
        colors = {
            str(row.asset_id): row.color
            for row in db_session.scalars(
                select(AssetTag)
                .where(AssetTag.project_id == project.id)
                .where(AssetTag.label == "ontology")
            )
        }
        assert colors == {first: "#16a34a", second: "#16a34a", third: "#dc2626"}

    def test_label_with_no_color_anywhere_stays_uncolored(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        asset_id = str(uuid.uuid4())
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=asset_id,
            label="fresh label",
        )
        row = db_session.scalars(
            select(AssetTag)
            .where(AssetTag.project_id == project.id)
            .where(AssetTag.label == "fresh label")
        ).one()
        assert row.color is None
