"""Bound workbooks copy with their binding and download with their complete source."""

from __future__ import annotations

import io
import json
import uuid

import pyarrow.parquet as pq
import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.library_transfers import LibraryTransferEntry
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.library import operations
from backend.modules.library.transfers.control import ledger_session
from backend.tests.integration.tabular.test_library_transfer_datatable import (
    _archive,
    _transfer,
    system,
)
from backend.tests.integration.tabular.test_library_transfer_datatable import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_library_transfer_datatable import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_library_transfer_datatable import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_library_transfer_datatable import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_library_transfer_datatable import library as library
from backend.tests.integration.tabular.test_library_transfer_datatable import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_library_transfer_datatable import world as world

pytestmark = pytest.mark.integration

AUTHORED = {"name": "Authored edits", "sheets": {"s": {"cellData": {"0": {"0": {"v": "全文"}}}}}}


def _workbook(w, *, folder=None) -> uuid.UUID:
    state = {**AUTHORED, "custom": {"lodge": {"data_table_id": str(w.table_id), "row_ids": []}}}
    with (
        tenant_scope(w.f.tenant),
        principal_scope(w.f.principal),
        Session(w.owner_engine) as owner,
    ):
        workbook = SpreadsheetWorkspace(
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            name="Bound workbook",
            data_source_kind="datatable",
            data_source_id=w.table_id,
            state_json=state,
        )
        with library_folder_scope(folder or w.root):
            owner.add(workbook)
            owner.commit()
        return workbook.id


def _items(identity: uuid.UUID) -> list[dict]:
    return [{"type": "spreadsheet_workspace", "id": str(identity)}]


def _copies(w) -> list[SpreadsheetWorkspace]:
    with Session(w.owner_engine) as session:
        return list(
            session.exec(
                select(SpreadsheetWorkspace).where(
                    SpreadsheetWorkspace.project_id == w.f.project,
                    col(SpreadsheetWorkspace.name) != "Bound workbook",
                )
            )
        )


def test_download_includes_authored_state_and_every_source_row(library, monkeypatch):
    w = library
    identity = _workbook(w)
    job = _transfer(w, monkeypatch, "download", items=_items(identity))
    assert job.state == "succeeded", job.error
    content = _archive(w, job)
    workbook = next(name for name in content if name.endswith("/workbook.json"))
    state = json.loads(content[workbook])["state_json"]
    assert state["sheets"]["s"]["cellData"]["0"]["0"]["v"] == "全文"
    rows = pq.read_table(
        io.BytesIO(content[workbook.replace("workbook.json", "source/rows.parquet")])
    )
    assert sorted(rows.column("id").to_pylist()) == list(range(10))


def test_download_refuses_when_a_source_row_is_hidden(library, monkeypatch):
    w = library
    identity = _workbook(w)
    w.grant(w.f.first)
    job = _transfer(w, monkeypatch, "download", items=_items(identity))
    assert job.state == "failed" and job.archive_key is None


def test_copy_keeps_binding_state_lineage_and_restrictions(library, monkeypatch):
    w = library
    with tenant_scope(w.f.tenant), Session(w.owner_engine) as owner:
        folder = operations.create_folder(owner, w.f.project, w.root, "First only")
        operations.set_folder_access(
            owner,
            w.f.project,
            folder,
            scopes=[{"dimension_id": str(w.f.dimension), "acceptable_keys": [str(w.f.first)]}],
            markings=[],
        )
        owner.commit()
    identity = _workbook(w, folder=folder)
    # A copy discloses no row the workbook does not, so a partial row grant suffices.
    w.grant(w.f.first)
    job = _transfer(w, monkeypatch, "copy", items=_items(identity))
    assert job.state == "succeeded", job.error
    (copied,) = _copies(w)
    assert (copied.data_source_kind, copied.data_source_id) == ("datatable", w.table_id)
    assert copied.state_json["sheets"] == AUTHORED["sheets"]
    with system(monkeypatch), Session(w.owner_engine) as session:
        edges = set(
            session.execute(
                text(
                    "SELECT upstream_kind, edge_type FROM asset_edges WHERE downstream_id=:d "
                    "AND upstream_id IN (:s, :t)"
                ),
                {"d": copied.id, "s": identity, "t": w.table_id},
            )
        )
    assert edges == {("spreadsheet_workspace", "derived_from"), ("datatable", "derived_from")}
    with system(monkeypatch), ledger_session() as session:
        entry = session.exec(
            select(LibraryTransferEntry).where(LibraryTransferEntry.job_id == job.id)
        ).one()
        assert entry.target["id"] == str(copied.id)
    # The copy sits in the open root but keeps the source folder's requirement.
    w.grant(w.f.second)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        assert session.get(SpreadsheetWorkspace, copied.id) is None


def test_copy_refuses_when_the_bound_source_is_unreadable(library, monkeypatch):
    w = library
    identity = _workbook(w)
    with tenant_scope(w.f.tenant), Session(w.owner_engine) as owner:
        folder = operations.create_folder(owner, w.f.project, w.root, "Hidden source")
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
    w.grant(w.f.second)
    job = _transfer(w, monkeypatch, "copy", items=_items(identity))
    assert job.state == "failed"
    assert _copies(w) == []


def test_revocation_after_admission_refuses_the_download(library, monkeypatch):
    w = library
    identity = _workbook(w)
    job = _transfer(
        w,
        monkeypatch,
        "download",
        items=_items(identity),
        before_content=lambda: w.grant(w.f.first),
    )
    assert job.plan_ready and job.state == "failed" and job.archive_key is None
