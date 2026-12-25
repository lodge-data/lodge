"""Real failed PostgreSQL COMMIT compensates exact scoped object writes."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.object_storage.transaction_writes import track_transaction_writes

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("savepoint", [False, True])
def test_failed_commit_cleans_original_scoped_storage(
    owner_engine, monkeypatch, tmp_path, savepoint
):
    source, other = uuid.uuid4(), uuid.uuid4()
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage", lambda: storage
    )
    with Session(owner_engine) as session:
        session.execute(text("SELECT 1"))
        nested = session.begin_nested() if savepoint else None
        with tenant_scope(source):
            storage.put("files/scoped", b"discarded")
            track_transaction_writes(session, ["files/scoped"])
        if nested is not None:
            nested.commit()
        session.execute(
            text(
                "CREATE TEMP TABLE failed_object_commit(id uuid PRIMARY KEY,"
                "parent uuid REFERENCES failed_object_commit(id) "
                "DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP"
            )
        )
        session.execute(
            text("INSERT INTO failed_object_commit VALUES(:id,:parent)"),
            {"id": uuid.uuid4(), "parent": uuid.uuid4()},
        )
        with tenant_scope(other):
            storage.put("files/scoped", b"retained")
            with pytest.raises(DBAPIError):
                session.commit()
            session.rollback()
            assert storage.get("files/scoped") == b"retained"
    with tenant_scope(source):
        assert not storage.exists("files/scoped")
