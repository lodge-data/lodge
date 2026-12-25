"""Actual SQL retains checked-out values and follows only their current row floors."""

import uuid

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.agent.project_sql_evidence import query_table_sql
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.transactions import commit_snapshot
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    capture_snapshot,
    require_snapshot_reference,
)
from backend.modules.permissions.data_access.table_row_access import (
    apply_table_row_rule,
    row_signer,
)
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.access.test_model_snapshot_access import model_case
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.modeling.test_model_snapshot_current_rows import _later_floor
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("population", ["original", "appended"])
@pytest.mark.parametrize("source_kind", ["table", "model"])
def test_sql_pins_original_values_and_current_original_row_requirements(
    world, monkeypatch, population, source_kind
):
    w = world
    w.grant(w.f.first, w.f.second)
    with system(monkeypatch), Session(w.owner_engine) as owner:
        rule = save_rule(owner, w, key="first", name="Authenticated SQL original rows")
        apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
        complete_rule(owner, rule)
    with model_case(w, monkeypatch) as case:
        with w.as_viewer() as reader:
            original = reader.table.live_transaction_id
            with open_governed_table_selection(
                reader.session, reader.table, case.user, columns=["score"], complete_rows=True
            ) as selection:
                batches = list(selection)
                rows = [row for batch in batches for row in batch.source_rows.to_pylist()]
            project = reader.session.get(Project, w.f.project)
            node = _persist_notification_run(reader.session, project, config={})
            sources = [
                {
                    "asset_kind": "datatable",
                    "asset_id": str(reader.table.id),
                    "properties": ["score"],
                    "table_scope": {"transaction": str(original), "columns": ["score"]},
                }
            ]
            if source_kind == "model":
                sources = [
                    {
                        "asset_kind": "model",
                        "asset_id": str(case.model),
                        "model_subject": {"kind": "run", "id": str(case.run)},
                    }
                ]
            initial = capture_snapshot(
                reader.session,
                project,
                node,
                {"input": "pinned"},
                actor_id=project.owner_id,
                purpose="input",
                parents=[],
                sources=sources,
                table_read_tuples=sorted(
                    {str(value) for batch in batches for value in batch.tuple_ids}
                ),
                table_export_tuples=sorted(
                    {
                        str(value)
                        for batch in batches
                        for value in batch.operation_tuple_ids["export"]
                    }
                ),
            )
            saved = capture_snapshot(
                reader.session,
                project,
                node,
                {"rows": [{"total": 450}]},
                actor_id=project.owner_id,
                parents=[{"snapshot": initial["snapshot_access"]}],
                sources=[],
            )
            reference = {"snapshot": saved["snapshot_access"]}
            run_id = node.run_id
            reader.session.commit()
        key, floor = _later_floor(w)
        with system(monkeypatch), Session(w.owner_engine) as owner:
            table = owner.get(DataTable, w.table_id)
            signer = row_signer(owner, w.f.project, table.id)
            sources = [signer.sources(row) for row in rows]
            if population == "original":
                sources[0].setdefault("read", {})["direct:" + str(key)] = str(floor)
            else:
                rows.append(
                    {
                        "id": 100,
                        "score": 1000,
                        "name": "New private row",
                        INTERNAL_ROW_ID_COLUMN: str(uuid.uuid4()),
                    }
                )
                sources.append({"read": {"direct:" + str(key): str(floor)}})
            for row, source in zip(rows, sources, strict=True):
                row["__lodge_access_tuple"] = owner.scalar(
                    text("SELECT lodge_combine_access_tuples(:p,CAST(:ids AS uuid[]))"),
                    {"p": w.f.project, "ids": list(source.get("read", {}).values())},
                )
                if row["__lodge_access_tuple"] is not None:
                    row["__lodge_access_tuple"] = str(row["__lodge_access_tuple"])
                row[ROW_PROVENANCE_COLUMN] = signer.stamp(row, source)
            commit_snapshot(
                owner,
                datatable_id=table.id,
                df=pd.DataFrame(rows),
                schema_snapshot=table.columns,
                idempotency_key="sql-current-rules",
            )
            owner.commit()
            apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
            complete_rule(owner, rule)
        with w.as_viewer() as reader:
            query = f'SELECT sum(score) AS total FROM "{reader.table.pg_table_name}"'
            if population == "original":
                with pytest.raises(
                    ManagedPipelineValidationError,
                    match=("original table inputs" if source_kind == "table" else "model content"),
                ):
                    require_snapshot_reference(
                        reader.session, w.f.project, run_id, reference, operation="read"
                    )
                with pytest.raises(PermissionError):
                    query_table_sql(
                        reader.session,
                        [reader.table],
                        case.user,
                        query,
                        transaction_overrides={reader.table.id: original},
                    )
            else:
                assert require_snapshot_reference(
                    reader.session, w.f.project, run_id, reference, operation="read"
                )
                result = query_table_sql(
                    reader.session,
                    [reader.table],
                    case.user,
                    query,
                    transaction_overrides={reader.table.id: original},
                )
                assert result.to_pylist() == [{"total": 450}]
