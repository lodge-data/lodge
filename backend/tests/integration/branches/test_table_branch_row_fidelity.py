"""Branch copying preserves exact nullable values authenticated in raw row evidence."""

import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.core.tables.ingestion.core import build_schema_snapshot
from backend.core.tables.transactions import commit_snapshot
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.table_row_access import (
    apply_table_row_rule,
    row_signer,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import native_storage as native_storage
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


def test_branch_copy_keeps_large_nullable_integer_and_its_row_mac(world, monkeypatch):
    w = world
    large = 2**60 + 1
    frame = pd.DataFrame(
        {
            "id": [0, 1],
            "score": pd.Series([large, None], dtype=object),
            "name": ["first", "second"],
        }
    )
    with system(monkeypatch), Session(w.owner_engine) as session:
        commit_snapshot(
            session,
            datatable_id=w.table_id,
            df=frame,
            schema_snapshot=[
                {**column, "type": "BIGINT"} if column["name"] == "score" else column
                for column in build_schema_snapshot(frame)
            ],
            idempotency_key=str(uuid.uuid4()),
        )
        session.commit()
        rule = save_rule(session, w, key="first", name="Exact integers")
        apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        complete_rule(session, rule)
        main = session.get(DataTable, w.table_id)
        assert read_datatable_arrow(session, main).column("score").to_pylist() == [large, None]
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="Exact copy")
        session.add(branch)
        session.commit()
        with selected_branch_scope(branch.id):
            copied = require_branch_owned_table(session, branch, main, action="change rows")
            session.commit()
            rows = read_datatable_arrow(session, copied).to_pylist()
            assert [row["score"] for row in rows] == [large, None]
            signer = row_signer(session, w.f.project, copied.id)
            assert all(signer.sources(row) for row in rows)


def test_replace_upload_on_a_branch_leaves_main_values_and_transaction_untouched(
    world, monkeypatch
):
    from backend.core.ontology.branch_scope import visible_scoped_row_or_none
    from backend.core.tables.ingestion.replace import replace_table_from_dataframe
    from backend.core.tables.producers import UPLOAD_PRODUCER_KIND

    w = world
    w.grant(w.f.first, w.f.second)
    with system(monkeypatch), Session(w.owner_engine) as session:
        source = session.get(DataTable, w.table_id)
        source.producer_kind = UPLOAD_PRODUCER_KIND
        source.source_filename = "source.csv"
        main_transaction = source.live_transaction_id
        session.add(source)
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="Upload replace")
        session.add(branch)
        session.commit()
        branch_id = branch.id
    with selected_branch_scope(branch_id), w.as_viewer() as viewer:
        replaced = replace_table_from_dataframe(
            viewer.session,
            datatable_id=w.table_id,
            project_id=w.f.project,
            df=pd.DataFrame({"id": [20], "score": [200], "name": ["new"]}),
            source_filename="branch.csv",
            content_hash="branch-bytes",
        )
        working = visible_scoped_row_or_none(viewer.session, DataTable, w.table_id)
        assert working.id == replaced.id != w.table_id
        assert replaced.project_branch_id == branch_id and replaced.row_count == 1
        assert read_datatable_arrow(viewer.session, working).column("id").to_pylist() == [20]
        viewer.session.commit()
    with w.as_viewer() as viewer:
        assert viewer.table.live_transaction_id == main_transaction
        assert viewer.table.row_count == 10
        assert read_datatable_arrow(viewer.session, viewer.table).column("id").to_pylist() == list(
            range(10)
        )
