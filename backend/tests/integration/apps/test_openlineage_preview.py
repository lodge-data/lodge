"""Integration tests for the OpenLineage admin preview endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.interop.openlineage import SCHEMA_URL
from backend.tests.integration.apps.openlineage_test_helpers import (
    bind_session,
    make_app,
    seed_entity,
)

pytestmark = pytest.mark.integration


class TestPreviewEndpoint:
    def test_preview_returns_event(self, db_session: Session, admin_user: User) -> None:
        entity = seed_entity(db_session, admin_user)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={
                "asset_kind": "entity",
                "asset_id": str(entity.id),
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["event"]["schemaURL"] == SCHEMA_URL
        assert body["event"]["eventType"] == "COMPLETE"
        assert body["event"]["outputs"][0]["name"].startswith(f"entity/{entity.id}")
        # Config snapshot present.
        assert "endpoint" in body
        assert "namespace" in body

    def test_preview_unknown_asset_kind_422(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={
                "asset_kind": "bogus",
                "asset_id": str(uuid.uuid4()),
            },
        )
        assert res.status_code == 422

    def test_preview_unknown_asset_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={
                "asset_kind": "entity",
                "asset_id": str(uuid.uuid4()),
            },
        )
        assert res.status_code == 404

    def test_preview_oversized_job_name_422(self, db_session: Session, admin_user: User) -> None:
        # /security: bounded query param. An admin can't push a
        # 1MB job_name through the editor and into the JSON body.
        entity = seed_entity(db_session, admin_user)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={
                "asset_kind": "entity",
                "asset_id": str(entity.id),
                "job_name": "x" * 300,  # over max_length=256
            },
        )
        assert res.status_code == 422

    def test_preview_invalid_job_name_chars_422(
        self, db_session: Session, admin_user: User
    ) -> None:
        entity = seed_entity(db_session, admin_user)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={
                "asset_kind": "entity",
                "asset_id": str(entity.id),
                "job_name": "name with spaces",
            },
        )
        assert res.status_code == 422

    def test_preview_response_omits_api_key(self, db_session: Session, admin_user: User) -> None:
        # /security regression: bearer token must NOT round-trip
        # through the browser. A future maintainer adding
        # ``api_key`` to the response model is a regression — pin
        # the omission here.
        entity = seed_entity(db_session, admin_user)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={"asset_kind": "entity", "asset_id": str(entity.id)},
        )
        assert res.status_code == 200
        body = res.json()
        assert "api_key" not in body
        assert "openlineage_api_key" not in body

    def test_preview_cross_tenant_404(self, db_session: Session, admin_user: User) -> None:
        # Asset owned by tenant_a; admin caller has no
        # X-Tenant-Id header → contextvar is None → cross-tenant
        # access surfaces as 404 (anti-enumeration), not 403.
        tenant_a = uuid.uuid4()
        entity = seed_entity(db_session, admin_user, tenant_id=tenant_a)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            "/api/admin/openlineage/preview",
            params={
                "asset_kind": "entity",
                "asset_id": str(entity.id),
            },
        )
        assert res.status_code == 404
