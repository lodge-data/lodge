"""A branch replace of a promoted table retires the Library File's edge on merge.

On a branch the replace writes the branch's working copy, so Main keeps the
File's rows and its ``File -> DataTable`` produces edge until the branch
merges. Merging a replaced working copy puts the upload's rows on Main, so
the File no longer produces them; merging any other edit keeps the edge.
"""

import uuid

import pandas as pd
import pytest
from sqlmodel import Session, col, select

from backend.core.files import create_file_asset
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.core.tables.ingestion.replace import replace_table_from_dataframe
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.models.assets.edges import AssetEdge
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_resources import promote_change
from backend.tests.integration.tabular.test_table_row_rule_backfill import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import native_storage as native_storage
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.tabular.test_table_row_rule_backfill import world as world

pytestmark = pytest.mark.integration

LIBRARY_NAME = "source.csv"
NEXT_EXPORT_NAME = "source-2026-11-25.csv"


def _promote_world_table(w, monkeypatch) -> uuid.UUID:
    """Make the world's table one promoted from a Library File, as promotion does."""

    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        table.producer_kind = UPLOAD_PRODUCER_KIND
        table.source_filename = LIBRARY_NAME
        session.add(table)
        file_asset = create_file_asset(
            session,
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            created_by=uuid.UUID(w.f.principal.principal_id),
            data=b"id,score,name\n0,0,a\n",
            filename=LIBRARY_NAME,
            content_type="text/csv",
            name=LIBRARY_NAME,
        )
        record_edge(
            session,
            upstream_kind=AssetKind.FILE,
            upstream_id=file_asset.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=w.table_id,
            edge_type="produces",
            edge_metadata={"kind": "structured_table_extraction", "source": "file_promotion"},
            downstream_locator={"table_index": 0},
            tenant_id=w.f.tenant,
        )
        session.commit()
        return file_asset.id


def _file_edges(w, monkeypatch, file_id: uuid.UUID) -> list[uuid.UUID]:
    with system(monkeypatch), Session(w.owner_engine) as session:
        return list(
            session.exec(
                select(AssetEdge.downstream_id)
                .where(col(AssetEdge.upstream_kind) == AssetKind.FILE.value)
                .where(col(AssetEdge.upstream_id) == file_id)
                .where(col(AssetEdge.edge_type) == "produces")
                .execution_options(include_all_project_branches=True)
            ).all()
        )


def _branch(w, monkeypatch, name: str) -> uuid.UUID:
    with system(monkeypatch), Session(w.owner_engine) as session:
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name=name)
        session.add(branch)
        session.commit()
        return branch.id


def _merge(w, monkeypatch, branch_id: uuid.UUID, working_id: uuid.UUID, fingerprint: str) -> None:
    # The merge reads the working copy in the branch's scope, as a merge run does.
    with system(monkeypatch), selected_branch_scope(branch_id), Session(w.owner_engine) as session:
        branch = session.get(ProjectBranch, branch_id)
        session.info["allow_project_branch_promotion"] = True
        try:
            promote_change(
                session,
                branch,
                MergeCommitEntry(
                    id=uuid.uuid4(),
                    resource_kind="datatable",
                    resource_id=working_id,
                    logical_resource_id=w.table_id,
                    display_name="Source",
                    change_type="updated",
                    fingerprint=fingerprint,
                ),
            )
            session.commit()
        finally:
            session.info.pop("allow_project_branch_promotion", None)


def test_merging_a_branch_replace_retires_the_main_file_edge(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    file_id = _promote_world_table(w, monkeypatch)
    branch_id = _branch(w, monkeypatch, "Next export")
    with selected_branch_scope(branch_id), w.as_viewer() as viewer:
        working = replace_table_from_dataframe(
            viewer.session,
            datatable_id=w.table_id,
            project_id=w.f.project,
            df=pd.DataFrame({"id": [20], "score": [200], "name": ["new"]}),
            source_filename=NEXT_EXPORT_NAME,
            content_hash="next-export-bytes",
        )
        working_id = working.id
        assert working_id != w.table_id
        assert working.source_filename == NEXT_EXPORT_NAME
        viewer.session.commit()

    # Main still holds the File's rows, so the File still produces Main's table.
    assert _file_edges(w, monkeypatch, file_id) == [w.table_id]
    with system(monkeypatch), Session(w.owner_engine) as session:
        assert session.get(DataTable, w.table_id).source_filename == LIBRARY_NAME

    _merge(w, monkeypatch, branch_id, working_id, "next-export")

    assert _file_edges(w, monkeypatch, file_id) == []
    with system(monkeypatch), Session(w.owner_engine) as session:
        main = session.get(DataTable, w.table_id)
        assert main.source_filename == NEXT_EXPORT_NAME
        assert read_datatable_arrow(session, main).column("id").to_pylist() == [20]


def test_merging_a_branch_edit_that_is_not_a_replace_keeps_the_file_edge(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    file_id = _promote_world_table(w, monkeypatch)
    branch_id = _branch(w, monkeypatch, "Rename")
    with selected_branch_scope(branch_id), w.as_viewer() as viewer:
        branch = viewer.session.get(ProjectBranch, branch_id)
        main_row = viewer.session.get(DataTable, w.table_id)
        working = require_branch_owned_table(viewer.session, branch, main_row, action="rename it")
        working.display_name = "Renamed source"
        viewer.session.add(working)
        working_id = working.id
        viewer.session.commit()

    _merge(w, monkeypatch, branch_id, working_id, "rename")

    # The rows are still the File's, so the File still produces the table.
    assert _file_edges(w, monkeypatch, file_id) == [w.table_id]
