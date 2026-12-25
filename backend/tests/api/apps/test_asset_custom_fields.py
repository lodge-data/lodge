"""Tests for admin schema CRUD and user value CRUD on custom fields."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


class TestSchemaAdmin:
    def test_create_text_field(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "priority",
                "field_type": "text",
                "required": False,
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["field_name"] == "priority"
        assert body["field_type"] == "text"

    def test_create_select_requires_options(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "status",
                "field_type": "select",
            },
        )
        assert res.status_code == 422

    def test_text_with_options_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "status2",
                "field_type": "text",
                "options": ["a", "b"],
            },
        )
        assert res.status_code == 422

    def test_field_name_must_be_snake_case(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "Not-Snake",
                "field_type": "text",
            },
        )
        assert res.status_code == 422

    def test_duplicate_field_is_409(self, admin_client: TestClient) -> None:
        body = {
            "asset_kind": "entity",
            "field_name": "owner",
            "field_type": "text",
        }
        r1 = admin_client.post("/api/admin/asset-custom-fields", json=body)
        r2 = admin_client.post("/api/admin/asset-custom-fields", json=body)
        assert r1.status_code == 201
        assert r2.status_code == 409

    def test_list_filters_by_kind(self, admin_client: TestClient) -> None:
        admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "entity",
                "field_name": "f1",
                "field_type": "text",
            },
        )
        admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "f2",
                "field_type": "text",
            },
        )
        res = admin_client.get("/api/admin/asset-custom-fields", params={"asset_kind": "entity"})
        names = {r["field_name"] for r in res.json()}
        assert "f1" in names
        assert "f2" not in names

    def test_delete_schema_removes_it(self, admin_client: TestClient) -> None:
        create = admin_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "temp",
                "field_type": "text",
            },
        )
        schema_id = create.json()["id"]
        res = admin_client.delete(f"/api/admin/asset-custom-fields/{schema_id}")
        assert res.status_code == 204
        listing = admin_client.get("/api/admin/asset-custom-fields").json()
        assert all(r["id"] != schema_id for r in listing)

    def test_non_admin_cannot_create(
        self,
        user_client: TestClient,
    ) -> None:
        res = user_client.post(
            "/api/admin/asset-custom-fields",
            json={
                "asset_kind": "document",
                "field_name": "x",
                "field_type": "text",
            },
        )
        # require_admin raises 403 for authenticated non-admins.
        assert res.status_code == 403


class TestValueCrud:
    def _seed_document(self, db_session: Session, project: Project) -> Document:
        doc = Document(
            project_id=project.id,
            title="custom-field-target",
            source_path=f"/custom-fields/{uuid.uuid4()}",
        )
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)
        return doc

    def _make_schema(
        self,
        admin_client: TestClient,
        field_type: str,
        *,
        field_name: str = "priority",
        required: bool = False,
        options: list[str] | None = None,
    ) -> dict:
        body: dict = {
            "asset_kind": "document",
            "field_name": field_name,
            "field_type": field_type,
            "required": required,
        }
        if options is not None:
            body["options"] = options
        res = admin_client.post("/api/admin/asset-custom-fields", json=body)
        assert res.status_code == 201, res.text
        return res.json()

    def test_set_and_get_text_value(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(admin_client, "text")
        asset_id = str(self._seed_document(db_session, project).id)
        put = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": "high",
            },
        )
        assert put.status_code == 200, put.text
        assert put.json()["value"] == "high"

        bundle = admin_client.get(
            f"/api/projects/{project.id}/custom-fields",
            params={"asset_kind": "document", "asset_id": asset_id},
        ).json()
        assert len(bundle["fields"]) == 1
        assert bundle["values"][0]["value"] == "high"

    def test_reject_wrong_type(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(admin_client, "number")
        asset_id = str(self._seed_document(db_session, project).id)
        res = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": "not-a-number",
            },
        )
        assert res.status_code == 422

    def test_boolean_rejects_coerced_int(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(admin_client, "boolean")
        asset_id = str(self._seed_document(db_session, project).id)
        res = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": 1,
            },
        )
        # Python ``bool`` is a subclass of ``int``; our coercer rejects
        # plain ints to avoid silent coercion.
        assert res.status_code == 422

    def test_select_restricts_to_options(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(
            admin_client,
            "select",
            field_name="phase",
            options=["alpha", "beta"],
        )
        asset_id = str(self._seed_document(db_session, project).id)
        good = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "phase",
                "value": "alpha",
            },
        )
        assert good.status_code == 200

        bad = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "phase",
                "value": "gamma",
            },
        )
        assert bad.status_code == 422

    def test_required_rejects_null(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(admin_client, "text", required=True)
        asset_id = str(self._seed_document(db_session, project).id)
        res = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": None,
            },
        )
        assert res.status_code == 422

    def test_unknown_field_is_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "field_name": "ghost_field",
                "value": "x",
            },
        )
        assert res.status_code == 404

    def test_update_replaces_value(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(admin_client, "text")
        asset_id = str(self._seed_document(db_session, project).id)
        admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": "low",
            },
        )
        r2 = admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": "medium",
            },
        )
        assert r2.status_code == 200
        assert r2.json()["value"] == "medium"

    def test_delete_value(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        self._make_schema(admin_client, "text")
        asset_id = str(self._seed_document(db_session, project).id)
        admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
                "value": "x",
            },
        )
        res = admin_client.delete(
            f"/api/projects/{project.id}/custom-fields",
            params={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "priority",
            },
        )
        assert res.status_code == 204
        bundle = admin_client.get(
            f"/api/projects/{project.id}/custom-fields",
            params={"asset_kind": "document", "asset_id": asset_id},
        ).json()
        assert bundle["values"] == []

    def test_bundle_hides_orphaned_values_after_schema_delete(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        schema = self._make_schema(admin_client, "text", field_name="legacy")
        asset_id = str(self._seed_document(db_session, project).id)
        admin_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "field_name": "legacy",
                "value": "keep",
            },
        )
        # Admin drops the schema. Value row stays in the DB as history
        # but must NOT surface in the bundle response.
        admin_client.delete(f"/api/admin/asset-custom-fields/{schema['id']}")
        bundle = admin_client.get(
            f"/api/projects/{project.id}/custom-fields",
            params={"asset_kind": "document", "asset_id": asset_id},
        ).json()
        assert bundle["fields"] == []
        assert bundle["values"] == []

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Seed the schema directly — ``admin_client`` and ``user_client``
        # share the underlying TestClient + header, so using both in one
        # test is an antipattern (whichever fixture resolves last wins).
        from backend.models.assets.custom_fields import AssetCustomFieldSchema

        db_session.add(
            AssetCustomFieldSchema(
                asset_kind="document",
                field_name="priority",
                field_type="text",
                required=False,
            )
        )
        db_session.commit()
        res = user_client.put(
            f"/api/projects/{project.id}/custom-fields",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "field_name": "priority",
                "value": "x",
            },
        )
        assert res.status_code == 404
