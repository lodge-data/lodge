"""Fresh-run recovery cannot reuse a baseline invalidated by committed failed cleanup."""
# ruff: noqa: F811

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text
from sqlmodel import col, select

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.tabular_mapping.materialization import (
    finalization,
    input_plan,
    native_store,
    selected_source,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import _fail_run
from backend.tests.integration.tabular.test_tabular_materialization_incremental_lifecycle import (
    _facts,
    _row,
    _run,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _mapping,
    _seed_entity_type,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


def test_fresh_run_after_committed_failed_cleanup_reconciles_full_source(
    db_session,
    project,
    monkeypatch,
    ledger,
):
    table, commit, blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    mapping = _mapping(
        db_session, table, property_provenance_mode="row", emit_identifier_claims=True
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": "time_series",
        "property_mappings": [],
        "time_series_properties": [
            {
                "property": "score",
                "timestamp_column": "observed_at",
                "value_column": "tier",
                "value_type": "number",
                "shadow": "latest",
            }
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    rows_by_table = {table.id: [_row(1), _row(2)]}
    source = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    base, base_file = commit("snapshot", rows_by_table[table.id])
    db_session.commit()
    baseline = _run(db_session, mapping, table, project)
    baseline_id = baseline.id
    delete_tx, _ = commit("upsert", [], base, vectors=[(base_file.id, 1)])
    pq.write_table(
        pa.Table.from_pylist([], schema=pa.Table.from_pylist([_row(1)]).schema),
        blobs[delete_tx.parquet_object_key],
    )
    rows_by_table[table.id] = [_row(1)]
    db_session.commit()

    class CompletionFailed(RuntimeError):
        pass

    def fail_terminal(*args, **kwargs):
        raise CompletionFailed("injected after durable cleanup before ref publication")

    with monkeypatch.context() as failure:
        failure.setattr(finalization, "complete_tabular_materialization", fail_terminal)
        with pytest.raises(CompletionFailed):
            _run(db_session, mapping, table, project, checkpoint=db_session.commit)
    db_session.rollback()
    failed = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id,
            col(TabularOntologyMaterializationRun.id) != baseline_id,
        )
    ).one()
    _fail_run(db_session, failed, "injected terminal failure")
    db_session.commit()
    failed_id = failed.id
    assert failed.execution_options["input_delta"]["selection_mode"] == "direct_identities"
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM entity_tabular_contributions WHERE mapping_id=:mapping"),
            {"mapping": mapping.id},
        )
        == 1
    )
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM entity_timeseries_source_refs WHERE mapping_id=:mapping"),
            {"mapping": mapping.id},
        )
        == 1
    )
    coverage = db_session.execute(
        text(
            "SELECT materialization_run_id,source_count FROM entity_timeseries_source_ref_coverage "
            "WHERE mapping_id=:mapping"
        ),
        {"mapping": mapping.id},
    ).one()
    assert tuple(coverage) == (failed_id, 1)
    recovered = _run(db_session, mapping, table, project)
    assert recovered.id not in (baseline_id, failed_id)
    assert recovered.execution_options["input_delta"]["selection_mode"] == "full"
    assert "cleanup_scope" not in recovered.execution_options["input_delta"]
    assert set(_facts(db_session, project.id)) == {"Account 1"}
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM entity_timeseries_source_refs WHERE mapping_id=:mapping"),
            {"mapping": mapping.id},
        )
        == 1
    )
    coverage = db_session.execute(
        text(
            "SELECT materialization_run_id,source_count FROM entity_timeseries_source_ref_coverage "
            "WHERE mapping_id=:mapping"
        ),
        {"mapping": mapping.id},
    ).one()
    assert tuple(coverage) == (recovered.id, 1)
