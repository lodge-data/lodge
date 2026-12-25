from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.modules.object_storage.transaction_writes import track_transaction_writes


def test_rolled_back_storage_writes_are_compensated(monkeypatch) -> None:
    deleted: list[str] = []
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage",
        lambda: SimpleNamespace(delete=deleted.append),
    )
    with Session(create_engine("sqlite://")) as session:
        session.exec(text("select 1"))
        track_transaction_writes(session, ["files/one", "files/two"])
        session.rollback()
    assert deleted == ["files/one", "files/two"]


def test_committed_storage_writes_are_retained(monkeypatch) -> None:
    deleted: list[str] = []
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage",
        lambda: SimpleNamespace(delete=deleted.append),
    )
    with Session(create_engine("sqlite://")) as session:
        session.exec(text("select 1"))
        track_transaction_writes(session, ["files/retained"])
        session.commit()
        session.rollback()
    assert deleted == []


def test_nested_commit_defers_acceptance_until_outer_transaction(monkeypatch) -> None:
    deleted: list[str] = []
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage",
        lambda: SimpleNamespace(delete=deleted.append),
    )
    with Session(create_engine("sqlite://")) as session:
        session.exec(text("select 1"))
        track_transaction_writes(session, ["files/outer"])
        with session.begin_nested():
            track_transaction_writes(session, ["files/nested"])
        session.rollback()
    assert deleted == ["files/nested", "files/outer"]


def test_nested_rollback_only_compensates_nested_writes(monkeypatch) -> None:
    deleted: list[str] = []
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage",
        lambda: SimpleNamespace(delete=deleted.append),
    )
    with Session(create_engine("sqlite://")) as session:
        session.exec(text("select 1"))
        track_transaction_writes(session, ["files/outer"])
        nested = session.begin_nested()
        track_transaction_writes(session, ["files/nested"])
        nested.rollback()
        assert deleted == ["files/nested"]
        session.commit()
    assert deleted == ["files/nested"]


def test_rollback_uses_the_original_storage_backend_and_tenant_scope(monkeypatch, tmp_path):
    import uuid

    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

    source_tenant, other_tenant = uuid.uuid4(), uuid.uuid4()
    backing = LocalFilesystemBackend(tmp_path)
    storage = TenantScopedBackend(backing)
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage", lambda: storage
    )
    with Session(create_engine("sqlite://")) as session:
        session.exec(text("select 1"))
        with tenant_scope(source_tenant):
            storage.put("files/same", b"source")
            track_transaction_writes(session, ["files/same"])
        with tenant_scope(other_tenant):
            storage.put("files/same", b"other")
            monkeypatch.setattr(
                "backend.modules.object_storage.transaction_writes.get_object_storage",
                lambda: (_ for _ in ()).throw(AssertionError("backend must be captured")),
            )
            session.rollback()
            assert storage.get("files/same") == b"other"
    with tenant_scope(source_tenant):
        assert not storage.exists("files/same")


def test_rollback_keeps_verified_tenantless_project_scope(monkeypatch, tmp_path):
    import uuid

    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.object_storage.tenant_scoped import (
        TenantScopedBackend,
        project_storage_scope,
    )

    source, other = uuid.uuid4(), uuid.uuid4()
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    monkeypatch.setattr(
        "backend.modules.object_storage.transaction_writes.get_object_storage", lambda: storage
    )
    with Session(create_engine("sqlite://")) as session:
        session.exec(text("select 1"))
        with project_storage_scope(None, source):
            storage.put("files/same", b"source")
            track_transaction_writes(session, ["files/same"])
        with project_storage_scope(None, other):
            storage.put("files/same", b"other")
            session.rollback()
            assert storage.get("files/same") == b"other"
    with project_storage_scope(None, source):
        assert not storage.exists("files/same")
