"""Connector sync advances one file and preserves every earlier source blob."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.files import create_file_asset
from backend.core.ingestion.connector_files import upsert_connector_file
from backend.core.ingestion.handlers import GenericFileAssetHandler, StructuredTableHandler
from backend.core.ingestion.structured_tables import ParsedTable
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.storage.base import FileInfo
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.versions import list_versions
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.contract


@pytest.fixture
def storage(monkeypatch):
    blobs = {}
    backend = Mock()
    backend.put.side_effect = lambda key, data, **_kwargs: blobs.__setitem__(key, data)
    backend.blobs = blobs
    monkeypatch.setattr("backend.core.security.malware.scan_bytes", lambda _data: None)
    return backend


def _upsert(session, connector, storage, data=b"first", path="provider-id", **kwargs):
    return upsert_connector_file(
        session,
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        connector_id=connector.id,
        source_path=path,
        data=data,
        filename=kwargs.get("filename", "Roster.xlsx"),
        content_type="application/octet-stream",
        name=kwargs.get("filename", "Roster.xlsx"),
        metadata={"connector_config_id": str(connector.id), "source_path": path},
        object_storage=storage,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("structured", [False, True])
async def test_real_handlers_reuse_file_and_keep_changed_bytes(
    db_session: Session, connector: ConnectorConfig, storage, monkeypatch, structured
):
    payload = [b"first"]

    async def read_file(_path):
        return payload[0]

    @contextmanager
    def session_factory():
        yield db_session

    if structured:
        monkeypatch.setattr(
            "backend.core.ingestion.structured_tables.parse_file_tables",
            lambda *_args: [
                ParsedTable(
                    dataframe=pd.DataFrame({"name": ["Example"]}),
                    display_name="Roster",
                    source_filename="Roster.xlsx",
                    source_path_suffix=None,
                    sheet_name=None,
                    sheet_index=None,
                    table_index=0,
                    table_count=1,
                )
            ],
        )
        table = DataTable(
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            display_name="Roster",
            pg_table_name="connector_file_identity_test",
            row_count=1,
            columns=[{"name": "name", "type": "TEXT"}],
        )
        db_session.add(table)
        db_session.flush()
        monkeypatch.setattr(
            "backend.core.tables.ingestion.core.create_table_from_dataframe",
            lambda **_kwargs: table,
        )
    handler = StructuredTableHandler() if structured else GenericFileAssetHandler()
    info = FileInfo(
        path="provider-id",
        name="Roster.xlsx",
        size=5,
        modified_at=datetime.now(timezone.utc),
        mime_type="application/octet-stream",
    )

    async def sync():
        result = await handler.handle(
            file_info=info,
            provider=SimpleNamespace(read_file=read_file),
            connector=connector,
            pipeline=SimpleNamespace(object_storage=storage),
            session_factory=session_factory,
        )
        assert result.status == "processed", result.error
        return db_session.get(FileAsset, result.file_id)

    first = await sync()
    original_id, original_key = first.id, first.blob_key
    await sync()
    assert storage.put.call_count == 1
    assert list_versions(db_session, "file", original_id) == []
    payload[0] = b"changed spreadsheet bytes"
    revised = await sync()
    assert revised.id == original_id
    assert revised.blob_key != original_key
    assert storage.blobs[original_key] == b"first"
    assert storage.blobs[revised.blob_key] == payload[0]
    versions = list_versions(db_session, "file", original_id)
    assert len(versions) == 1
    assert versions[0].snapshot["blob_key"] == original_key
    assert versions[0].snapshot["content_hash"] != revised.content_hash
    assert len(db_session.exec(select(FileAsset)).all()) == 1
    if structured:
        edges = db_session.exec(
            select(AssetEdge).where(
                AssetEdge.upstream_kind == "file",
                AssetEdge.downstream_id == table.id,
            )
        ).all()
        assert len(edges) == 1
        assert edges[0].upstream_id == original_id


def test_legacy_duplicates_are_archived_with_snapshots_and_links(
    db_session: Session, connector: ConnectorConfig, storage
):
    originals = []
    for content in [b"oldest", b"second", b"third"]:
        file = create_file_asset(
            db_session,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            created_by=None,
            data=content,
            filename="Roster.xlsx",
            content_type="application/octet-stream",
            name="Roster.xlsx",
            metadata={"connector_config_id": str(connector.id), "source_path": "provider-id"},
            object_storage=storage,
        )
        originals.append((file.id, file.blob_key))
    db_session.flush()
    survivor = _upsert(db_session, connector, storage, data=b"latest")
    assert survivor.id == originals[0][0]
    versions = list_versions(db_session, "file", survivor.id)
    assert [v.snapshot["blob_key"] for v in versions] == [originals[0][1]]
    for old_id, key in originals[1:]:
        old = db_session.get(FileAsset, old_id)
        assert old.archived_at is not None
        assert old.deleted_at is None
        assert old.blob_key == key
        assert old.extra_metadata["superseded_by_file_id"] == str(survivor.id)
        assert [v.snapshot["blob_key"] for v in list_versions(db_session, "file", old_id)] == [key]
    edges = db_session.exec(select(AssetEdge).where(AssetEdge.downstream_id == survivor.id)).all()
    assert {edge.upstream_id for edge in edges} == {old_id for old_id, _ in originals[1:]}
    for edge in edges:
        assert edge.tenant_id == connector.tenant_id
        assert edge.project_branch_id == survivor.project_branch_id
        assert edge.emitter_kind == "system"
        assert edge.created_by is None and edge.model_id is None and edge.conversation_id is None
        assert edge.edge_metadata["emitter_tool_name"] == "connector_file_consolidation"
        envelope = edge.edge_metadata["provenance_envelope"]
        assert envelope["emitter"] == {
            "kind": "system",
            "tool_name": "connector_file_consolidation",
        }
        assert "actor" not in envelope
    _upsert(db_session, connector, storage, data=b"latest")
    assert len(list_versions(db_session, "file", survivor.id)) == len(versions)


def test_consolidated_history_retains_original_file_access(
    owner_engine, engine, access_fixture, storage
):
    f = access_fixture
    connector = SimpleNamespace(id=uuid.uuid4(), project_id=f.project, tenant_id=f.tenant)
    with Session(owner_engine) as session:
        survivor = _upsert(session, connector, storage, data=b"public original")
        duplicate = create_file_asset(
            session,
            project_id=f.project,
            tenant_id=f.tenant,
            created_by=None,
            data=b"private legacy export",
            filename="Roster.xlsx",
            content_type="application/octet-stream",
            name="Roster.xlsx",
            metadata={"connector_config_id": str(connector.id), "source_path": "provider-id"},
            object_storage=storage,
        )
        _upsert(session, connector, storage, data=b"fresh provider bytes")
        survivor_id, duplicate_id = survivor.id, duplicate.id
        private_key = duplicate.blob_key
        # Tightening a historical copy after consolidation must still protect
        # its bytes. Copying that snapshot onto the survivor loses this link.
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text("UPDATE files SET own_access_tuple_id=:requirement WHERE id=:id"),
            {"requirement": requirement, "id": duplicate_id},
        )
        session.commit()
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        history = list_versions(session, "file", survivor_id)
        assert len(history) == 1
        assert all(version.snapshot["blob_key"] != private_key for version in history)
        assert list_versions(session, "file", duplicate_id) == []
        assert session.get(FileAsset, duplicate_id) is None


def test_source_and_connector_identity_and_rename(db_session, connector, storage):
    first = _upsert(db_session, connector, storage)
    renamed = _upsert(db_session, connector, storage, filename="Renamed.xlsx")
    assert renamed.id == first.id
    assert renamed.filename == "Renamed.xlsx"
    assert _upsert(db_session, connector, storage, path="another-id").id != first.id
    other = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
    )
    assert _upsert(db_session, other, storage).id != first.id


def test_archived_source_stays_archived_on_repeated_sync(db_session, connector, storage):
    original = _upsert(db_session, connector, storage)
    original.archived_at = datetime.now(timezone.utc)
    archived_at = original.archived_at
    db_session.add(original)
    db_session.flush()
    updated = _upsert(db_session, connector, storage, data=b"updated hidden source")
    assert updated.id == original.id
    assert updated.archived_at == archived_at
    assert len(db_session.exec(select(FileAsset)).all()) == 1
    assert len(list_versions(db_session, "file", original.id)) == 1

    _upsert(db_session, connector, storage, data=b"updated hidden source")
    assert len(list_versions(db_session, "file", original.id)) == 1


def test_restored_copy_continues_sync_after_original_is_deleted(db_session, connector, storage):
    original = _upsert(db_session, connector, storage)
    restored = create_file_asset(
        db_session,
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        created_by=None,
        data=b"earlier copy",
        filename="Roster.xlsx",
        content_type="application/octet-stream",
        name="Roster.xlsx",
        metadata={"connector_config_id": str(connector.id), "source_path": "provider-id"},
        object_storage=storage,
    )
    _upsert(db_session, connector, storage, data=b"latest")
    original.deleted_at = datetime.now(timezone.utc)
    restored.archived_at = None
    db_session.add(original)
    db_session.add(restored)
    db_session.flush()
    continued = _upsert(db_session, connector, storage, data=b"new revision")
    assert continued.id == restored.id
    assert continued.archived_at is None
    assert "superseded_by_file_id" not in continued.extra_metadata
    assert _upsert(db_session, connector, storage, data=b"new revision").id == restored.id
    active = [
        row
        for row in db_session.exec(select(FileAsset)).all()
        if row.deleted_at is None and row.archived_at is None
    ]
    assert [row.id for row in active] == [restored.id]


def test_failed_blob_write_rolls_back_consolidation(db_session, connector, storage):
    first = _upsert(db_session, connector, storage)
    old_key = first.blob_key
    storage.put.side_effect = OSError("storage unavailable")
    with pytest.raises(OSError), db_session.begin_nested():
        _upsert(db_session, connector, storage, data=b"new")
    db_session.refresh(first)
    assert first.blob_key == old_key
    assert list_versions(db_session, "file", first.id) == []


def test_other_project_and_tenant_rows_are_never_adopted(db_session, connector, storage, project):
    first = _upsert(db_session, connector, storage)
    other_project = Project(
        name="Other project",
        owner_id=project.owner_id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.flush()
    other = SimpleNamespace(
        id=connector.id,
        project_id=other_project.id,
        tenant_id=connector.tenant_id,
    )
    assert _upsert(db_session, other, storage).id != first.id
    drifted = create_file_asset(
        db_session,
        project_id=connector.project_id,
        tenant_id=None,
        created_by=None,
        data=b"wrong tenant",
        filename="Roster.xlsx",
        content_type="application/octet-stream",
        metadata={"connector_config_id": str(connector.id), "source_path": "provider-id"},
        object_storage=storage,
    )
    assert _upsert(db_session, connector, storage).id == first.id
    assert drifted.archived_at is None
    assert drifted.content_hash != first.content_hash


def test_branch_sync_leaves_main_file_unchanged(db_session, connector, storage):
    main = _upsert(db_session, connector, storage)
    main_key = main.blob_key
    branch = ProjectBranch(
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        name="File revision",
    )
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        branched = _upsert(db_session, connector, storage, data=b"branch bytes")
        assert branched.id != main.id
        assert _upsert(db_session, connector, storage, data=b"updated branch").id == branched.id
    db_session.refresh(main)
    assert main.blob_key == main_key
    assert main.archived_at is None
    assert _upsert(db_session, connector, storage).id == main.id


def test_concurrent_first_syncs_share_one_file(owner_engine, storage):
    barrier = Barrier(2)
    with Session(owner_engine) as session:
        user = User(email=f"file-test-{uuid.uuid4().hex}@example.com", display_name="File test")
        session.add(user)
        session.flush()
        project = Project(name="Concurrent file test", owner_id=user.id)
        session.add(project)
        session.commit()
        user_id, project_id = user.id, project.id
    connector = SimpleNamespace(id=uuid.uuid4(), project_id=project_id, tenant_id=None)

    def sync():
        with (
            principal_scope(AccessPrincipal("guest", "pytest-fixture")),
            Session(owner_engine) as session,
        ):
            barrier.wait(timeout=5)
            file = _upsert(session, connector, storage)
            file_id = file.id
            session.commit()
            return file_id

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(lambda _: sync(), range(2)))
        assert ids[0] == ids[1]
        assert storage.put.call_count == 1
    finally:
        with Session(owner_engine) as session:
            session.delete(session.get(Project, project_id))
            session.delete(session.get(User, user_id))
            session.commit()
