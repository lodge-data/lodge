"""Transfer evidence uses the deployed guest schema and current active identity."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.guests import Guest
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.permissions.data_access.operation_requirements import admitted_tuple_evidence
from backend.tests.support.data_access import access_fixture as access_fixture


def test_guest_transfer_evidence_rechecks_real_status_and_tenant(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        operations.project_root(owner, f.project)
        guest = Guest(tenant_id=f.tenant, status="active", created_via="invite")
        source = AppWorkspace(
            project_id=f.project, tenant_id=f.tenant, name="Guest admitted source", source_files={}
        )
        owner.add_all([guest, source])
        owner.commit()
        guest_id, source_id = guest.id, source.id
    try:
        for status, tenant, allowed in (
            ("active", f.tenant, True),
            ("invited", f.tenant, False),
            ("suspended", f.tenant, False),
            ("active", uuid.uuid4(), False),
        ):
            with owner_engine.begin() as connection:
                connection.execute(
                    text("UPDATE guests SET status=:status,tenant_id=:tenant WHERE id=:id"),
                    {"status": status, "tenant": tenant, "id": guest_id},
                )
            with (
                tenant_scope(f.tenant),
                principal_scope(AccessPrincipal("guest", str(guest_id))),
                Session(engine) as session,
            ):
                if allowed:
                    assert not admitted_tuple_evidence(
                        session, f.project, AssetKind.APP_WORKSPACE, source_id, "export"
                    )
                else:
                    with pytest.raises(DBAPIError) as denied:
                        admitted_tuple_evidence(
                            session, f.project, AssetKind.APP_WORKSPACE, source_id, "export"
                        )
                    assert getattr(denied.value.orig, "pgcode", None) == "42501"
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM guests WHERE id=:id"), {"id": guest_id})
