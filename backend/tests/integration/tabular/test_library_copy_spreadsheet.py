"""Cleared source foreign keys cannot turn a cached workbook into authored data."""

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.library import operations
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import assert_transfer_format
from backend.modules.library.transfers.copy_spreadsheet import clone_spreadsheet
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("source_kind", ["datatable", "document", "blank"])
def test_cached_source_workbook_cannot_copy_after_source_fk_is_cleared(
    engine, owner_engine, access_fixture, source_kind
):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        operations.project_root(session, f.project)
        source = SpreadsheetWorkspace(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Cached source workbook",
            data_source_kind=source_kind,
            state_json={"custom": {"lodge": {"data_table_id": str(uuid.uuid4())}}},
        )
        session.add(source)
        session.commit()
        identity = source.id
        with pytest.raises(HTTPException) as format_held:
            assert_transfer_format(ItemRef("spreadsheet_workspace", identity), source, copy=True)
        assert format_held.value.status_code == 409
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(HTTPException) as refused:
            clone_spreadsheet(session, f.project, identity, user, uuid.uuid4(), lambda: None)
        # A missing retained-source receipt may already hide the whole cached
        # row. If visible, the complete-format guard refuses it before a copy.
        assert refused.value.status_code in (404, 409)
    with Session(owner_engine) as session:
        assert (
            len(
                session.exec(
                    select(SpreadsheetWorkspace).where(SpreadsheetWorkspace.project_id == f.project)
                ).all()
            )
            == 1
        )
