"""Directory reads replace current staff, preserve history, and stay project scoped."""

import json
import time
import uuid
from contextlib import nullcontext

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.sources.google_directory import (
    GoogleDirectoryError,
    GoogleDirectorySource,
    table_row,
)
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


@pytest.fixture(params=["native", "iceberg"])
def directory(request, db_session, session_factory, connector, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", request.param)
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}", lambda **kw: nullcontext()
        )
    connector.connector_type = "google_directory"
    db_session.add(connector)
    db_session.commit()
    instance = GoogleDirectorySource({}, {})
    instance.bind_runtime(session_factory=session_factory, connector=connector)
    # The HTTP/grant path is covered separately. These tests exercise real governed storage.
    monkeypatch.setattr(instance, "access_token", lambda: "fixture")
    instance.complete = True
    return instance


def publish(instance):
    return instance.finalize_sync(
        session_factory=instance.session_factory,
        connector=instance.connector,
        processed_document_ids=[],
    )


def tables(session, connector):
    session.expire_all()
    return {
        t.source_path.split(":")[-1]: t
        for t in session.scalars(
            select(DataTable).where(DataTable.connector_config_id == connector.id)
        ).all()
    }


def test_refresh_renames_suspends_removes_and_restores_without_duplicate_tables(
    directory, db_session
):
    source = directory
    source.rows = [
        table_row({"id": "a", "primaryEmail": "old@example.invalid"}),
        table_row({"id": "departed"}),
    ]
    publish(source)
    first = tables(db_session, source.connector)
    ids = {kind: t.id for kind, t in first.items()}
    first_tx = first["users"].live_transaction_id
    old_rows = read_datatable_rows(db_session, first["users"], include_internal_columns=True).rows
    row_id = next(r["__row_id"] for r in old_rows if r["id"] == "a")

    source.rows = [table_row({"id": "a", "primaryEmail": "new@example.invalid", "suspended": True})]
    for _ in range(2):
        publish(source)
        current = tables(db_session, source.connector)
        assert {kind: t.id for kind, t in current.items()} == ids
        rows = read_datatable_rows(db_session, current["users"], include_internal_columns=True).rows
        assert len(rows) == 1
        assert rows[0]["email"] == "new@example.invalid"
        assert rows[0]["suspended"] is True
        assert rows[0]["__row_id"] == row_id
    assert current["users"].live_transaction_id != first_tx
    historical = read_datatable_rows(db_session, current["users"], transaction_id=first_tx).rows
    assert {r["id"] for r in historical} == {"a", "departed"}
    source.rows = []
    publish(source)
    assert read_datatable_rows(db_session, tables(db_session, source.connector)["users"]).rows == []
    source.rows = [table_row({"id": "a", "primaryEmail": "old@example.invalid"})]
    publish(source)
    restored = read_datatable_rows(db_session, tables(db_session, source.connector)["users"]).rows
    assert restored[0]["email"] == "old@example.invalid"
    assert json.loads(restored[0]["source_json"])["id"] == "a"


def test_incomplete_duplicate_and_cancelled_reads_preserve_current_tables(directory, db_session):
    source = directory
    source.rows = [table_row({"id": "a"})]
    publish(source)
    before = tables(db_session, source.connector)["users"].live_transaction_id
    source.rows *= 2
    with pytest.raises(GoogleDirectoryError, match="duplicate"):
        publish(source)
    source.complete = False
    with pytest.raises(GoogleDirectoryError, match="incomplete"):
        publish(source)
    source.complete = True
    source.set_cancel_checker(lambda: True)
    with pytest.raises(GoogleDirectoryError, match="cancelled"):
        publish(source)
    assert tables(db_session, source.connector)["users"].live_transaction_id == before


def test_other_project_with_same_source_ids_cannot_replace_first_directory(directory, db_session):
    source = directory
    source.rows = [table_row({"id": "same", "primaryEmail": "first@example.invalid"})]
    publish(source)
    first_ids = {k: t.id for k, t in tables(db_session, source.connector).items()}
    first = db_session.get(Project, source.connector.project_id)
    other_project = Project(
        name="Other directory", owner_id=first.owner_id, tenant_id=first.tenant_id
    )
    db_session.add(other_project)
    db_session.flush()
    other = ConnectorConfig(
        project_id=other_project.id,
        tenant_id=other_project.tenant_id,
        connector_type="google_directory",
        credentials_encrypted="fixture",
    )
    db_session.add(other)
    db_session.commit()
    original = source.connector
    source.connector = other
    source.rows = [table_row({"id": "same", "primaryEmail": "other@example.invalid"})]
    publish(source)
    assert all(t.id not in first_ids.values() for t in tables(db_session, other).values())
    first_users = tables(db_session, original)["users"]
    assert read_datatable_rows(db_session, first_users).rows[0]["email"] == "first@example.invalid"


@pytest.mark.parametrize("revoked", ["account", "connector", "background", "project"])
def test_revocation_before_publication_rolls_back_the_staff_snapshot(
    directory, db_session, monkeypatch, revoked
):
    from backend.core.connectors.sources import google_directory_table as publisher

    source = directory
    owner = db_session.get(Project, source.connector.project_id).owner_id
    account = ConnectorAccount(
        owner_user_id=owner,
        tenant_id=source.connector.tenant_id,
        connector_type="google_directory",
        display_name="Directory",
        credentials_encrypted="fixture",
        audience="projects",
        project_ids=[str(source.connector.project_id)],
        background_enabled=True,
    )
    db_session.add(account)
    db_session.flush()
    source.connector.account_id = account.id
    db_session.add(source.connector)
    db_session.commit()
    source.credentials["__lodge_background"] = True
    source.rows = [table_row({"id": "old"})]
    publish(source)
    before = tables(db_session, source.connector)["users"].live_transaction_id
    source.rows = [table_row({"id": "new"})]
    create_table = publisher.create_table_from_dataframe

    def revoke_during_storage(**kwargs):
        check = kwargs["before_publish"]

        def before_publish(session, table):
            if revoked == "connector":
                source.connector.status = "disconnected"
                session.add(source.connector)
            else:
                if revoked == "account":
                    account.status = "revoked"
                elif revoked == "background":
                    account.background_enabled = False
                else:
                    account.project_ids = []
                session.add(account)
            session.flush()
            check(session, table)

        return create_table(**{**kwargs, "before_publish": before_publish})

    monkeypatch.setattr(publisher, "create_table_from_dataframe", revoke_during_storage)
    with pytest.raises(GoogleDirectoryError, match="unavailable|not granted|Background"):
        publish(source)
    current = tables(db_session, source.connector)["users"]
    assert current.live_transaction_id == before
    assert read_datatable_rows(db_session, current).rows[0]["id"] == "old"


@pytest.mark.parametrize("storage_format", ["native", "iceberg"])
def test_first_import_with_real_credential_sessions_does_not_lock_itself(
    engine, owner_engine, monkeypatch, tmp_path, storage_format
):
    from sqlalchemy import text

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.models.access.users import User
    from backend.tests.support.database_fixtures import (
        DEFAULT_TEST_TENANT_ID,
        FIXTURE_READER,
        ensure_fixture_reader,
    )

    ensure_fixture_reader(owner_engine)
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", storage_format)
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))

    def factory():
        session = Session(engine, expire_on_commit=False)
        session.execute(text("SET lock_timeout = '1s'"))
        return session

    monkeypatch.setattr("backend.core.db.session._session_factory", factory)
    with principal_scope(FIXTURE_READER), factory() as session:
        owner = User(
            email=f"directory-{uuid.uuid4().hex}@example.invalid",
            display_name="Directory owner",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        session.add(owner)
        session.flush()
        project = Project(name="Directory locking", owner_id=owner.id, tenant_id=owner.tenant_id)
        session.add(project)
        session.flush()
        account = ConnectorAccount(
            owner_user_id=owner.id,
            tenant_id=owner.tenant_id,
            connector_type="google_directory",
            display_name="Directory",
            audience="projects",
            project_ids=[str(project.id)],
            credentials_encrypted=encrypt_credentials(
                {"access_token": "fixture", "expires_at": time.time() + 3600}
            ),
        )
        session.add(account)
        session.flush()
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="google_directory",
            account_id=account.id,
            credentials_encrypted="",
            config_json={},
        )
        session.add(connector)
        session.commit()
    try:
        with principal_scope(AccessPrincipal("user", str(owner.id))):
            source = GoogleDirectorySource({"__lodge_actor_id": str(owner.id)}, {})
            source.bind_runtime(session_factory=factory, connector=connector)
            source.rows = [table_row({"id": "staff"})]
            source.complete = True
            publish(source)
            with factory() as session:
                current = tables(session, connector)["users"]
                assert read_datatable_rows(session, current).rows[0]["id"] == "staff"
    finally:
        with principal_scope(FIXTURE_READER), factory() as session:
            session.delete(session.get(Project, project.id))
            session.flush()
            session.delete(session.get(ConnectorAccount, account.id))
            session.delete(session.get(User, owner.id))
            session.commit()


@pytest.mark.asyncio
async def test_real_directory_read_publishes_all_staff(directory, db_session, monkeypatch):
    from backend.core.connectors.sources.base import SyncMode

    source = directory
    responses = [
        {"users": [{"id": "u", "name": {"fullName": "Staff Person"}}], "nextPageToken": "next"},
        {"users": [{"id": "v", "suspended": True}]},
    ]
    monkeypatch.setattr(source, "request", lambda path, params: responses.pop(0))
    _ = [r async for r in source.streams()[0].read_records(SyncMode.FULL_REFRESH)]
    publish(source)
    current = tables(db_session, source.connector)["users"]
    rows = read_datatable_rows(db_session, current).rows
    assert len(rows) == 2
    assert next(r for r in rows if r["id"] == "u")["full_name"] == "Staff Person"
    assert next(r for r in rows if r["id"] == "v")["suspended"] is True
    from backend.models.assets.edges import AssetEdge

    edges = db_session.scalars(
        select(AssetEdge).where(
            AssetEdge.upstream_id == source.connector.id, AssetEdge.downstream_id == current.id
        )
    ).all()
    assert len(edges) == 1
    assert edges[0].tenant_id == source.connector.tenant_id
