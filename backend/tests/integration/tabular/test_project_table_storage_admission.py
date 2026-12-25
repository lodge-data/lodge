"""Project cleanup claims require the actual user, lease, transaction and key set."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.db.owner_operations import drop_asset_table
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.operations.project_deletions import ProjectDeletion
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.table_storage_project import (
    claim_project_table_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import native_storage as native_storage
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.tabular.test_table_row_rule_backfill import world as world

pytestmark = pytest.mark.integration


def test_claim_checks_persisted_lease_actor_key_digest_and_transaction(world, monkeypatch):
    w = world
    actor = uuid.UUID(w.f.principal.principal_id)
    lease = uuid.uuid4()
    user = AuthUser(
        user_id=str(actor), tenant_id=w.f.tenant, email="remove@example.test", display_name="Owner"
    )
    with system(monkeypatch), Session(w.owner_engine) as session:
        job = ProjectDeletion(
            target_project_id=w.f.project,
            project_name="Remove source",
            tenant_id=w.f.tenant,
            requested_by=actor,
            principal=user.model_dump(mode="json"),
            status="running",
            lease_token=lease,
            lease_expires_at=utcnow() + timedelta(minutes=5),
            deadline_at=utcnow() + timedelta(hours=1),
            attempt_count=1,
        )
        session.add(job)
        drop_asset_table(session, session.get(DataTable, w.table_id).pg_table_name)
        session.delete(session.get(Project, w.f.project))
        session.commit()
        job_id = job.id
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        for bad_lease in (uuid.uuid4(),):
            with pytest.raises(DBAPIError) as denied, session.begin_nested():
                claim_project_table_storage(session, w.f.project, job_id, bad_lease, user, [])
            assert denied.value.orig.pgcode == "42501"
        for update in (
            {"cancelled": True, "lease": lease, "expires": utcnow() + timedelta(minutes=5)},
            {"cancelled": False, "lease": None, "expires": utcnow() + timedelta(minutes=5)},
            {"cancelled": False, "lease": lease, "expires": utcnow() - timedelta(seconds=1)},
        ):
            with Session(w.owner_engine) as owner:
                owner.execute(
                    text(
                        "UPDATE project_deletions SET cancel_requested=:cancelled, "
                        "lease_token=:lease,lease_expires_at=:expires WHERE id=:id"
                    ),
                    {"id": job_id, **update},
                )
                owner.commit()
            with pytest.raises(DBAPIError) as denied, session.begin_nested():
                claim_project_table_storage(session, w.f.project, job_id, lease, user, [])
            assert denied.value.orig.pgcode == "42501"
        with Session(w.owner_engine) as owner:
            owner.execute(
                text(
                    "UPDATE project_deletions SET cancel_requested=false,lease_token=:lease,"
                    "lease_expires_at=now()+interval '5 minutes' WHERE id=:id"
                ),
                {"id": job_id, "lease": lease},
            )
            owner.commit()
        with principal_scope(None), pytest.raises(PermissionError):
            claim_project_table_storage(session, w.f.project, job_id, lease, user, [])
        with (
            tenant_scope(uuid.uuid4()),
            pytest.raises(DBAPIError) as denied,
            session.begin_nested(),
        ):
            claim_project_table_storage(session, w.f.project, job_id, lease, user, [])
        assert denied.value.orig.pgcode == "42501"
        other = user.model_copy(update={"user_id": str(uuid.uuid4())})
        with principal_scope(AccessPrincipal("user", other.user_id)):
            with pytest.raises(DBAPIError) as denied, session.begin_nested():
                claim_project_table_storage(session, w.f.project, job_id, lease, other, [])
            assert denied.value.orig.pgcode == "42501"
        claims = {
            "project": str(w.f.project),
            "tenant": str(w.f.tenant),
            "actor": str(actor),
            "job": str(job_id),
            "lease": str(lease),
            "operation": "claim",
            "keys_digest": session.scalar(text("SELECT encode(digest('[]','sha256'),'hex')")),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
        }
        payload, signature = sign_auth_assertion("lodge-db:project-table-cleanup", claims)
        query = text("SELECT lodge_claim_project_table_storage(:p,:s,CAST(:keys AS text[]))")
        with pytest.raises(DBAPIError) as denied, session.begin_nested():
            session.scalar(query, {"p": payload, "s": signature, "keys": ["other"]})
        assert denied.value.orig.pgcode == "42501"
        with pytest.raises(DBAPIError) as denied, session.begin_nested():
            session.scalar(query, {"p": payload, "s": "0" * 64, "keys": []})
        assert denied.value.orig.pgcode == "42501"
        result = session.scalar(query, {"p": payload, "s": signature, "keys": []})
        assert result["claimed"] and not result["retained"]
        session.commit()
        with pytest.raises(DBAPIError) as denied, session.begin_nested():
            session.scalar(query, {"p": payload, "s": signature, "keys": []})
        assert denied.value.orig.pgcode == "42501"
