"""Cleanup HTTP controls enforce live runtime identity and exact signed targets."""

import uuid
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.tables import cleanup_jobs
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.access.users import User
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


def test_actual_http_owner_commands_hide_other_owners_and_audit_retry(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    original = AuthUser(
        user_id=w.f.principal.principal_id,
        tenant_id=w.f.tenant,
        email="cleanup@example.test",
        display_name="Cleanup owner",
    )
    with (
        tenant_scope(w.f.tenant),
        principal_scope(w.f.principal),
        Session(w.owner_engine) as session,
    ):
        archive_to_parquet(session, w.table_id)
        session.commit()
        archive_to_parquet(session, w.table_id)
        session.commit()
        job_id = session.scalar(
            text(
                "SELECT id FROM access_work WHERE project_id=:p AND kind='storage_cleanup' "
                "AND requested_by=:actor ORDER BY created_at LIMIT 1"
            ),
            {"p": w.f.project, "actor": uuid.UUID(original.user_id)},
        )
        assert job_id is not None
        other = User(
            tenant_id=w.f.tenant,
            email=f"other-{uuid.uuid4()}@example.test",
            display_name="Other administrator",
            is_admin=True,
        )
        session.add(other)
        session.commit()
        other_user = AuthUser(
            user_id=str(other.id),
            tenant_id=w.f.tenant,
            email=other.email,
            display_name=other.display_name,
            is_admin=True,
        )

    @contextmanager
    def sessions():
        with Session(w.engine) as session:
            yield session

    monkeypatch.setattr(cleanup_jobs, "get_session", sessions)
    current = [original]
    app = FastAPI()
    app.include_router(cleanup_jobs.router, prefix="/api/tables")
    app.dependency_overrides[get_current_user] = lambda: current[0]

    @app.middleware("http")
    async def admitted_identity(request, call_next):
        user = current[0]
        with tenant_scope(w.f.tenant), principal_scope(AccessPrincipal("user", user.user_id)):
            return await call_next(request)

    path = f"/api/tables/cleanup-jobs/{job_id}"
    params = {"project_id": str(w.f.project)}
    with TestClient(app) as client:
        page = client.get("/api/tables/cleanup-jobs", params=params)
        assert page.status_code == 200, page.text
        assert page.json()["total"] == 1
        assert page.json()["jobs"][0]["total"] is None
        assert "object_key" not in page.text and "datatables/" not in page.text
        current[0] = other_user
        assert client.get("/api/tables/cleanup-jobs", params=params).json() == {
            "jobs": [],
            "total": 0,
        }
        assert client.get(path, params=params).status_code == 404
        assert client.post(path + "/cancel", params=params).status_code == 404
        current[0] = original
        cancelled = client.post(path + "/cancel", params=params)
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        retried = client.post(path + "/retry", params=params)
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "queued"
        assert client.post(path + "/retry", params=params).status_code == 409
    with Session(w.owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM domain_events WHERE project_id=:p AND verb IN "
                    "('asset.storage_cleanup.cancel_requested','asset.storage_cleanup.retried')"
                ),
                {"p": w.f.project},
            )
            == 2
        )
        session.execute(
            text(
                "DELETE FROM domain_events WHERE project_id=:p AND verb IN "
                "('asset.storage_cleanup.cancel_requested','asset.storage_cleanup.retried')"
            ),
            {"p": w.f.project},
        )
        session.delete(session.get(User, uuid.UUID(other_user.user_id)))
        session.commit()


def test_runtime_sql_cannot_skip_the_cleanup_admission(world):
    with world.as_viewer() as viewer:
        with pytest.raises(DBAPIError) as error, viewer.session.begin_nested():
            viewer.session.scalar(
                text("SELECT lodge_read_table_storage_cleanup(:p,NULL,25,0)"),
                {"p": world.f.project},
            )
        assert error.value.orig.pgcode == "42501"
