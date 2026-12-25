"""Rule workers fence action-produced tables with cancellation and leases."""

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.operations import function_tables
from backend.tests.integration.pipelines.test_rule_function_long_runtime import _execute
from backend.tests.integration.pipelines.test_rule_function_long_runtime import (
    long_rule as long_rule,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("long_rule", ["save_tables"], indirect=True)
@pytest.mark.parametrize("cancel", [False, True])
def test_worker_publishes_or_rolls_back_tables(
    long_rule, engine, owner_engine, monkeypatch, tmp_path, cancel
):
    ids, token = long_rule
    storage = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")

    create = function_tables.create_table_from_dataframe

    def create_and_cancel(*args, **kwargs):
        result = create(*args, **kwargs)
        if cancel:
            with owner_engine.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE ontology_operation_executions SET cancel_requested_at=now() "
                        "WHERE id=:id"
                    ),
                    {"id": ids["execution"]},
                )
        return result

    monkeypatch.setattr(function_tables, "create_table_from_dataframe", create_and_cancel)
    _execute(engine, ids["execution"], token)
    with Session(owner_engine) as session:
        run = session.get(OntologyOperationRun, ids["run"])
        tables = session.exec(select(DataTable).where(DataTable.producer_ref == str(run.id))).all()
        if cancel:
            assert run.status == "cancelled"
            assert tables == []
        else:
            assert run.status == "succeeded"
            assert len(tables) == 1
            assert run.result["result"]["outputs"][0]["asset_id"] == str(tables[0].id)
