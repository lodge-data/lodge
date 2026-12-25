"""Which assets a record hold hides, as a request's governed session sees them.

The app data page asks this for every mapped table it can't read, to tell a
table whose access is being re-checked from one the viewer may not open.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_holds import asset_held, held_ids
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_held_ids_names_only_the_held_assets(engine, owner_engine, access_fixture) -> None:
    f = access_fixture
    held, free = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds"
                "(project_id, target_kind, target_id, operations) "
                "VALUES (:p, 'datatable', :id, ARRAY['read'])"
            ),
            {"p": f.project, "id": held},
        )
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert held_ids(session, AssetKind.DATATABLE, [held, free, held]) == {held}
            assert held_ids(session, AssetKind.DATATABLE, [free]) == set()
            assert held_ids(session, AssetKind.DATATABLE, []) == set()
            # A hold is per kind: the same id under another kind is not held.
            assert held_ids(session, AssetKind.TRANSFORM, [held]) == set()
            assert asset_held(session, AssetKind.DATATABLE, [free, held]) is True
            assert asset_held(session, AssetKind.DATATABLE, [free]) is False
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lodge_private.access_record_holds WHERE target_id = :id"),
                {"id": held},
            )
