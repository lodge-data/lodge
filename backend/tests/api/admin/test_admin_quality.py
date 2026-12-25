"""Tests for the admin CRUD endpoints on data_quality_rules."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.quality import RULE_TYPES, record_quality_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _doc(session: Session, project: Project) -> Document:
    d = Document(
        project_id=project.id,
        title=f"d-{uuid.uuid4()}",
        source_path="/x",
        chunk_count=0,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


class TestAdminQualityCRUD:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        assert user_client.get("/api/admin/quality-rules").status_code == 403
        assert user_client.get("/api/admin/quality-rules/types").status_code == 403

    def test_list_exposes_rule_types(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/quality-rules")
        assert res.status_code == 200
        body = res.json()
        assert set(body["rule_types"]) == set(RULE_TYPES)

    def test_type_catalog_exposes_supported_config_schemas(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/admin/quality-rules/types")
        assert res.status_code == 200
        body = res.json()
        by_type = {entry["rule_type"]: entry for entry in body["rule_types"]}

        assert set(by_type) == set(RULE_TYPES)
        assert by_type["not_null"]["supported"] is True
        assert by_type["not_null"]["config_schema"]["properties"] == {}
        assert by_type["freshness"]["supported"] is True
        assert "max_age_hours" in by_type["freshness"]["config_schema"]["properties"]
        assert by_type["row_count_delta"]["supported"] is True
        assert {"min", "max"} == set(by_type["row_count_delta"]["config_schema"]["properties"])
        assert by_type["unique"]["supported"] is True
        assert by_type["unique"]["config_schema"]["required"] == ["column"]
        assert by_type["range"]["supported"] is True
        assert by_type["range"]["config_schema"]["required"] == ["column"]
        assert by_type["range"]["config_schema"]["properties"]["min"]["type"] == "string"
        assert by_type["range"]["config_schema"]["properties"]["max"]["type"] == "string"
        assert by_type["regex"]["supported"] is True
        assert by_type["regex"]["config_schema"]["required"] == ["column", "pattern"]
        assert by_type["referential_integrity"]["supported"] is True
        assert by_type["referential_integrity"]["config_schema"]["required"] == [
            "column",
            "target_table_id",
            "target_column",
        ]
        assert (
            by_type["referential_integrity"]["config_schema"]["properties"]["target_table_id"][
                "format"
            ]
            == "uuid"
        )
        assert by_type["custom_sql"]["supported"] is True
        assert by_type["custom_sql"]["config_schema"]["required"] == ["sql"]
        assert by_type["custom_sql"]["config_schema"]["properties"]["sql"]["format"] == "textarea"

    def test_asset_options_searches_assets_from_db(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)

        res = admin_client.get(
            "/api/admin/quality-rules/asset-options",
            params={"q": doc.title, "kind": "document"},
        )

        assert res.status_code == 200
        body = res.json()
        hit = next(h for h in body["hits"] if h["id"] == str(doc.id))
        assert hit["name"] == doc.title
        assert hit["kind"] == "document"
        assert hit["project_id"] == str(project.id)
        assert hit["project_name"] == project.name

    def test_asset_options_can_browse_by_kind_with_empty_query(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)

        res = admin_client.get(
            "/api/admin/quality-rules/asset-options",
            params={"kind": "document"},
        )

        assert res.status_code == 200
        ids = {hit["id"] for hit in res.json()["hits"]}
        assert str(doc.id) in ids

    def test_create_and_list(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "via-api",
                "rule_type": "not_null",
                "schedule_cron": "*/30 * * * *",
            },
        )
        assert res.status_code == 201
        created = res.json()
        rule_id = created["id"]
        assert created["schedule_cron"] == "*/30 * * * *"
        assert created["retry_count"] == 0
        assert created["asset_name"] == doc.title
        assert created["latest_outcome"] is None

        listing = admin_client.get("/api/admin/quality-rules").json()
        ids = {r["id"] for r in listing["rules"]}
        assert rule_id in ids

    def test_create_unknown_type_is_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "bad",
                "rule_type": "nonsense_type",
            },
        )
        assert res.status_code == 400

    def test_create_invalid_schedule_is_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "bad-schedule",
                "rule_type": "not_null",
                "schedule_cron": "not a cron",
            },
        )
        assert res.status_code == 400

    def test_patch_updates_fields(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        created = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "patchable",
                "rule_type": "not_null",
            },
        ).json()
        rule_id = created["id"]

        res = admin_client.patch(
            f"/api/admin/quality-rules/{rule_id}",
            json={
                "enabled": False,
                "description": "paused",
                "schedule_cron": "0 * * * *",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["enabled"] is False
        assert body["description"] == "paused"
        assert body["schedule_cron"] == "0 * * * *"

    def test_patch_can_clear_schedule(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        created = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "clear-schedule",
                "rule_type": "not_null",
                "schedule_cron": "0 * * * *",
            },
        ).json()

        res = admin_client.patch(
            f"/api/admin/quality-rules/{created['id']}",
            json={"schedule_cron": None},
        )

        assert res.status_code == 200
        assert res.json()["schedule_cron"] is None

    def test_patch_missing_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            f"/api/admin/quality-rules/{uuid.uuid4()}",
            json={"enabled": False},
        )
        assert res.status_code == 404

    def test_delete(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        created = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "deletable",
                "rule_type": "not_null",
            },
        ).json()
        rule_id = created["id"]

        res = admin_client.delete(f"/api/admin/quality-rules/{rule_id}")
        assert res.status_code == 204

        stored = db_session.get(DataQualityRule, uuid.UUID(rule_id))
        assert stored is None

    def test_delete_missing_is_404(self, admin_client: TestClient) -> None:
        assert admin_client.delete(f"/api/admin/quality-rules/{uuid.uuid4()}").status_code == 404

    def test_list_includes_latest_run_status(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        rule = DataQualityRule(
            asset_kind="document",
            asset_id=doc.id,
            name="latest-status",
            rule_type="not_null",
        )
        db_session.add(rule)
        db_session.commit()
        db_session.refresh(rule)
        record_quality_run(
            db_session,
            rule=rule,
            outcome="fail",
            message="chunk_count=0",
        )
        db_session.commit()

        res = admin_client.get("/api/admin/quality-rules")

        assert res.status_code == 200
        row = next(r for r in res.json()["rules"] if r["id"] == str(rule.id))
        assert row["asset_name"] == doc.title
        assert row["latest_outcome"] == "fail"
        assert row["latest_message"] == "chunk_count=0"
        assert row["latest_ran_at"] is not None

    def test_run_now_evaluates_one_rule(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        created = admin_client.post(
            "/api/admin/quality-rules",
            json={
                "asset_kind": "document",
                "asset_id": str(doc.id),
                "name": "run-now",
                "rule_type": "not_null",
            },
        ).json()

        res = admin_client.post(f"/api/admin/quality-rules/{created['id']}/run")

        assert res.status_code == 200
        body = res.json()
        assert body["latest_outcome"] == "fail"
        assert body["latest_message"] == "chunk_count=0"
        assert body["latest_ran_at"] is not None
