"""Tests for the per-asset quality endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.quality import create_rule, evaluate_rule

pytestmark = pytest.mark.integration


def _doc(session: Session, project: Project, chunks: int = 5) -> Document:
    d = Document(
        project_id=project.id,
        title=f"doc-{uuid.uuid4()}",
        source_path="/x",
        chunk_count=chunks,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


class TestAssetQualityGet:
    def test_returns_rules_runs_and_latest(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project, chunks=3)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="not-empty",
            rule_type="not_null",
        )
        db_session.commit()
        evaluate_rule(db_session, rule)
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{doc.id}/quality")
        assert res.status_code == 200
        body = res.json()
        assert len(body["rules"]) == 1
        assert body["rules"][0]["name"] == "not-empty"
        assert len(body["runs"]) == 1
        assert body["runs"][0]["outcome"] == "pass"
        assert str(rule.id) in body["latest_by_rule"]
        assert body["latest_by_rule"][str(rule.id)]["outcome"] == "pass"

    def test_no_rules_returns_empty_lists(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = admin_client.get(f"/api/assets/document/{doc.id}/quality")
        assert res.status_code == 200
        body = res.json()
        assert body["rules"] == []
        assert body["runs"] == []
        assert body["latest_by_rule"] == {}

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/quality")
        assert res.status_code == 404

    def test_missing_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/assets/document/{uuid.uuid4()}/quality")
        assert res.status_code == 404

    def test_history_limit_caps_runs(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="spam",
            rule_type="not_null",
        )
        db_session.commit()
        for _ in range(10):
            evaluate_rule(db_session, rule)
        db_session.commit()

        res = admin_client.get(f"/api/assets/document/{doc.id}/quality?history_limit=3")
        body = res.json()
        assert len(body["runs"]) == 3


class TestAssetQualityRun:
    def test_post_runs_every_enabled_rule(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project, chunks=5)
        create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="live",
            rule_type="not_null",
        )
        create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="dead",
            rule_type="not_null",
            enabled=False,
        )
        db_session.commit()

        res = admin_client.post(f"/api/assets/document/{doc.id}/quality/run")
        assert res.status_code == 200
        body = res.json()
        # Only the enabled rule produced a run.
        rule_names_in_runs = {r["rule_name"] for r in body["runs"]}
        assert "live" in rule_names_in_runs
        assert "dead" not in rule_names_in_runs

    def test_run_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = user_client.post(f"/api/assets/document/{doc.id}/quality/run")
        assert res.status_code == 404
