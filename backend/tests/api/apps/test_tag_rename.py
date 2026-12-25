"""Tests for ``POST /api/projects/{pid}/tags/rename``."""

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


def _labels_on(db_session: Session, *, project: Project, asset_id: str) -> set[str]:
    rows = list(
        db_session.scalars(
            select(AssetTag.label)
            .where(AssetTag.project_id == project.id)
            .where(AssetTag.asset_id == uuid.UUID(asset_id))
        )
    )
    return set(rows)


class TestNoCollision:
    def test_renames_in_place_when_target_label_unused(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Three assets all carry "draft"; new_label "Draft" is
        # unused — clean rename, no merge.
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
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "draft", "new_label": "Draft"},
        )
        assert res.status_code == 200
        assert res.json() == {"renamed": 3, "merged": 0}
        # All three assets now show the new label, none the old.
        for aid in (a, b, c):
            assert _labels_on(db_session, project=project, asset_id=aid) == {"Draft"}


class TestCollisionMerge:
    def test_merges_when_asset_has_both_labels(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Asset A has both labels; asset B has only old. Rename
        # should: delete A's old (merge into existing new); update
        # B's old to new.
        a = str(uuid.uuid4())
        b = str(uuid.uuid4())
        _tag(admin_client, project=project, asset_kind="document", asset_id=a, label="old")
        _tag(admin_client, project=project, asset_kind="document", asset_id=a, label="new")
        _tag(admin_client, project=project, asset_kind="document", asset_id=b, label="old")
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "old", "new_label": "new"},
        )
        assert res.status_code == 200
        assert res.json() == {"renamed": 1, "merged": 1}
        # Both assets carry only the new label now.
        assert _labels_on(db_session, project=project, asset_id=a) == {"new"}
        assert _labels_on(db_session, project=project, asset_id=b) == {"new"}


class TestIdempotent:
    def test_re_run_after_clean_returns_zeros(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        a = str(uuid.uuid4())
        _tag(admin_client, project=project, asset_kind="document", asset_id=a, label="x")
        # First rename moves x → y.
        first = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "x", "new_label": "y"},
        )
        assert first.json() == {"renamed": 1, "merged": 0}
        # Second rename: nothing to rewrite (x doesn't exist).
        second = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "x", "new_label": "y"},
        )
        assert second.status_code == 200
        assert second.json() == {"renamed": 0, "merged": 0}


class TestValidation:
    def test_same_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "foo", "new_label": "foo"},
        )
        assert res.status_code == 422

    def test_empty_old_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "", "new_label": "y"},
        )
        assert res.status_code == 422

    def test_too_long_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "x", "new_label": "y" * 129},
        )
        assert res.status_code == 422


class TestProjectIsolation:
    def test_other_project_tags_not_renamed(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Create a SECOND project; tag the same label there. The
        # rename on project A must not touch project B's tags.
        from backend.models.projects.projects import Project as ProjectModel

        other = ProjectModel(
            id=uuid.uuid4(),
            name="other-rename",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        a_in_proj = str(uuid.uuid4())
        a_in_other = str(uuid.uuid4())
        _tag(
            admin_client,
            project=project,
            asset_kind="document",
            asset_id=a_in_proj,
            label="shared",
        )
        # Tag in other project via the other project's endpoint.
        res = admin_client.post(
            f"/api/projects/{other.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": a_in_other,
                "label": "shared",
            },
        )
        assert res.status_code == 201
        # Rename in project — only project's tag should change.
        rename_res = admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "shared", "new_label": "renamed"},
        )
        assert rename_res.json() == {"renamed": 1, "merged": 0}
        # Project's asset has new label.
        assert _labels_on(db_session, project=project, asset_id=a_in_proj) == {"renamed"}
        # Other project's asset still has old label.
        other_labels = set(
            db_session.scalars(
                select(AssetTag.label)
                .where(AssetTag.project_id == other.id)
                .where(AssetTag.asset_id == uuid.UUID(a_in_other))
            )
        )
        assert other_labels == {"shared"}


class TestAuditEmit:
    def test_domain_event_emitted_with_counts(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = str(uuid.uuid4())
        b = str(uuid.uuid4())
        _tag(admin_client, project=project, asset_kind="document", asset_id=a, label="o")
        _tag(admin_client, project=project, asset_kind="document", asset_id=a, label="n")
        _tag(admin_client, project=project, asset_kind="document", asset_id=b, label="o")
        before = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == "asset.tag.renamed"))
        )
        admin_client.post(
            f"/api/projects/{project.id}/tags/rename",
            json={"old_label": "o", "new_label": "n"},
        )
        after = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.verb == "asset.tag.renamed"))
        )
        assert len(after) == len(before) + 1
        evt = after[-1]
        assert evt.payload["old_label"] == "o"
        assert evt.payload["new_label"] == "n"
        assert evt.payload["renamed_count"] == 1
        assert evt.payload["merged_count"] == 1
