"""Library data table copies and downloads are complete, restricted and worker-admitted."""

from __future__ import annotations

import io
import json
import os
import uuid
import zipfile

import pyarrow.parquet as pq
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.db import session as db_sessions
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.access.metadata import table_metadata
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.assets.folders import AssetFolderPlacement
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.modules.library import operations
from backend.modules.library.transfers import archive_run, copy_run
from backend.modules.library.transfers.control import ledger_session
from backend.modules.library.transfers.download import library_download_or_404
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.read_bindings import capture_viewer_binding
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_legacy_copy_sources import _user
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.workers import access_context, runtime
from backend.workers.library_transfers import run_library_transfer

pytestmark = pytest.mark.integration


@pytest.fixture
def library(copied_world, monkeypatch):
    """A row-ruled table whose viewer holds both row keys, run through the real worker."""
    w = copied_world
    monkeypatch.setattr(db_sessions, "_session_factory", lambda: Session(w.engine))
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(w.owner_engine))
    monkeypatch.setattr(settings, "new_table_storage_format", w.storage_format)
    with tenant_scope(w.f.tenant), Session(w.owner_engine) as owner:
        w.root = operations.project_root(owner, w.f.project)
        owner.commit()
    yield w
    with w.owner_engine.begin() as connection:
        for statement in (
            "DELETE FROM domain_events WHERE actor_id=CAST(:u AS uuid)",
            "DELETE FROM asset_edges WHERE created_by=CAST(:u AS uuid)",
        ):
            connection.execute(text(statement), {"u": w.f.principal.principal_id})


def _restrict_column(w, monkeypatch, column: str, requirement: AccessRequirements) -> uuid.UUID:
    with system(monkeypatch), Session(w.owner_engine) as session:
        required = intern_requirements(session, w.f.project, requirement)
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'direct',:s,"
                "'datatable',:s,:column,:t)"
            ),
            {"p": w.f.project, "s": w.table_id, "column": column, "t": required},
        )
        session.commit()
    return required


def _transfer(
    w, monkeypatch, operation: str, *, items=None, before_content=None
) -> LibraryTransfer:
    user = _user(w)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal):
        binding = capture_viewer_binding(user)
    request = {
        "operation": operation,
        "items": items or [{"type": "datatable", "id": str(w.table_id)}],
        "binding": binding,
    }
    if operation == "copy":
        request["destination_id"] = str(w.root)
    job_id = uuid.uuid4()
    with Session(w.owner_engine) as owner:
        owner.add(
            LibraryTransfer(
                id=job_id,
                project_id=w.f.project,
                tenant_id=w.f.tenant,
                principal_kind="user",
                principal_id=user.user_id,
                request=request,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        owner.commit()
    if before_content is not None:
        # The plan admits the item under the original grants; the content phase
        # runs after this change, as a worker would after a later revocation.
        module, name = (
            (copy_run, "_clone") if operation == "copy" else (archive_run, "export_entry")
        )
        original = getattr(module, name)

        def revoked(*args, **kwargs):
            before_content()
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, revoked)
    with principal_scope(None), access_context.scheduler_access_scope():
        run_library_transfer.fn(str(job_id))
        with ledger_session() as session:
            return session.get(LibraryTransfer, job_id)


def _archive(w, job: LibraryTransfer) -> dict[str, bytes]:
    with project_storage_scope(w.f.tenant, w.f.project):
        payload = get_object_storage().get(job.archive_key)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _library_copies(w) -> list[uuid.UUID]:
    with Session(w.owner_engine) as session:
        return list(
            session.exec(
                select(DataTable.id).where(
                    DataTable.project_id == w.f.project,
                    col(DataTable.producer_kind) == "library",
                )
            )
        )


def test_download_contains_every_row_at_the_current_version(library, monkeypatch):
    w = library
    job = _transfer(w, monkeypatch, "download")
    assert job.state == "succeeded", job.error
    content = _archive(w, job)
    table_member = next(name for name in content if name.endswith("/table.json"))
    metadata = json.loads(content[table_member])
    rows = pq.read_table(io.BytesIO(content[table_member.replace("table.json", "rows.parquet")]))
    assert metadata["row_count"] == rows.num_rows == 10
    assert sorted(rows.column("id").to_pylist()) == list(range(10))
    assert rows.column_names == ["id", "score", "name"]
    with system(monkeypatch), Session(w.owner_engine) as session:
        source = session.get(DataTable, w.table_id)
        assert metadata["version"] == str(source.live_transaction_id)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        assert library_download_or_404(session, job.id, _user(w), job.archive_key)
    # Redemption requires every row requirement the archive disclosed.
    w.grant(w.f.first)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        with pytest.raises(HTTPException) as refused:
            library_download_or_404(session, job.id, _user(w), job.archive_key)
    assert refused.value.status_code == 404


@pytest.mark.parametrize("operation", ["download", "copy"])
def test_hidden_row_refuses_instead_of_omitting_it(library, monkeypatch, operation):
    w = library
    w.grant(w.f.first)
    job = _transfer(w, monkeypatch, operation)
    assert job.state == "failed" and job.archive_key is None
    assert _library_copies(w) == []


@pytest.mark.parametrize("operation", ["download", "copy"])
def test_hidden_column_refuses_at_admission(library, monkeypatch, operation):
    w = library
    _restrict_column(w, monkeypatch, "score", AccessRequirements(markings=frozenset({w.f.marking})))
    job = _transfer(w, monkeypatch, operation)
    assert job.state == "failed" and job.archive_key is None and not job.plan_ready
    assert _library_copies(w) == []


@pytest.mark.parametrize("operation", ["download", "copy"])
def test_revocation_after_admission_is_refused_by_the_worker(library, monkeypatch, operation):
    w = library
    job = _transfer(w, monkeypatch, operation, before_content=lambda: w.grant(w.f.first))
    assert job.plan_ready
    assert job.state == "failed" and job.archive_key is None
    assert _library_copies(w) == []


def test_copy_keeps_rows_columns_restrictions_and_lineage(library, monkeypatch):
    w = library
    _restrict_column(
        w,
        monkeypatch,
        "score",
        AccessRequirements(frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.second}))})),
    )
    job = _transfer(w, monkeypatch, "copy")
    assert job.state == "succeeded", job.error
    with (
        principal_scope(None),
        access_context.scheduler_access_scope(),
        ledger_session() as session,
    ):
        entry = session.exec(
            select(LibraryTransferEntry).where(LibraryTransferEntry.job_id == job.id)
        ).one()
    copy_id = uuid.UUID(entry.target["id"])
    assert entry.target["type"] == "datatable" and _library_copies(w) == [copy_id]
    with system(monkeypatch), Session(w.owner_engine) as session:
        source = session.get(DataTable, w.table_id)
        copied = session.get(DataTable, copy_id)
        assert copied.storage_format == w.storage_format
        assert sorted(
            read_datatable_arrow(session, copied).select(["id", "score", "name"]).to_pylist(),
            key=lambda row: row["id"],
        ) == sorted(
            read_datatable_arrow(session, source).select(["id", "score", "name"]).to_pylist(),
            key=lambda row: row["id"],
        )
        placement = session.get(AssetFolderPlacement, (w.f.project, "datatable", copy_id))
        assert placement is not None and placement.folder_id == w.root
        edge = session.execute(
            text(
                "SELECT edge_type, edge_metadata->>'operation' FROM asset_edges "
                "WHERE upstream_kind='datatable' AND upstream_id=:s "
                "AND downstream_kind='datatable' AND downstream_id=:d"
            ),
            {"s": w.table_id, "d": copy_id},
        ).one()
        assert tuple(edge) == ("derived_from", "copy")
    # A viewer holding only the first key sees the copy exactly as the source:
    # the first key's rows and the open row, without the second key's column.
    w.grant(w.f.first)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        copied = session.get(DataTable, copy_id)
        visible = read_datatable_arrow(session, copied)
        assert sorted(visible.column("id").to_pylist()) == [0, 2, 4, 6, 8, 9]
        assert [column["name"] for column in table_metadata(session, copied).columns] == [
            "id",
            "name",
        ]


def test_copy_out_of_a_restricted_folder_keeps_the_folder_requirement(library, monkeypatch):
    w = library
    with tenant_scope(w.f.tenant), Session(w.owner_engine) as owner:
        folder = operations.create_folder(owner, w.f.project, w.root, "First only")
        operations.move_items(
            owner, w.f.project, [operations.ItemRef("datatable", w.table_id)], folder
        )
        operations.set_folder_access(
            owner,
            w.f.project,
            folder,
            scopes=[{"dimension_id": str(w.f.dimension), "acceptable_keys": [str(w.f.first)]}],
            markings=[],
        )
        owner.commit()
    job = _transfer(w, monkeypatch, "copy")
    assert job.state == "succeeded", job.error
    copy_id = _library_copies(w)[0]
    with system(monkeypatch), Session(w.owner_engine) as session:
        placement = session.get(AssetFolderPlacement, (w.f.project, "datatable", copy_id))
        assert placement.folder_id == w.root
    # The copy sits in the open root yet still needs the source folder's key.
    w.grant(w.f.second)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        assert session.get(DataTable, copy_id) is None
    w.grant(w.f.first, w.f.second)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        assert session.get(DataTable, copy_id) is not None


def test_copy_keeps_the_source_record_requirement(library, monkeypatch):
    w = library
    with system(monkeypatch), Session(w.owner_engine) as session:
        required = intern_requirements(
            session,
            w.f.project,
            AccessRequirements(
                frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.first}))})
            ),
        )
        session.execute(
            text(
                "INSERT INTO access_requirement_contributions(tenant_id,project_id,target_kind,"
                "target_id,source_kind,source_id,tuple_id) "
                "VALUES(:tenant,:p,'datatable',:s,'direct',:s,:t)"
            ),
            {"tenant": w.f.tenant, "p": w.f.project, "s": w.table_id, "t": required},
        )
        session.execute(
            text("SELECT lodge_recompute_access_requirement(:p,'datatable',:s)"),
            {"p": w.f.project, "s": w.table_id},
        )
        session.commit()
    job = _transfer(w, monkeypatch, "copy")
    assert job.state == "succeeded", job.error
    copy_id = _library_copies(w)[0]
    w.grant(w.f.second)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        assert session.get(DataTable, copy_id) is None
