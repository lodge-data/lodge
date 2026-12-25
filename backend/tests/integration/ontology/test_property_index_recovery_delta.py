"""A real transaction append inherits failed index debt from its source baseline."""
# ruff: noqa: F811

import uuid

import pytest
from sqlmodel import col, select

from backend.core.runtime import Claimed, claim_run
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.tables.tabular_property_index import TabularPropertyIndexWorkEntity
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    GRAPH_REFRESH_OPTION,
    defer_or_enqueue_graph_refresh,
)
from backend.modules.ontology.tabular_mapping.materialization import input_plan, selected_source
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    schedule_property_index_run,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.integration.tabular.materialization_lifecycle_support import _run
from backend.tests.integration.tabular.test_tabular_materialization_incremental_lifecycle import (
    _row,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _mapping,
    _seed_entity_type,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table
from backend.tests.unit.tabular.test_tabular_property_index_runs import _Lease
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


def _publish(session, parent):
    pending = parent.execution_options["property_index_work_pending"]
    child = schedule_property_index_run(
        session,
        materialization_run=parent,
        rows_total=pending["rows_total"],
        scratch_generation=uuid.UUID(pending["generation"]),
    )
    defer_or_enqueue_graph_refresh(session, parent)
    session.commit()
    return child


@pytest.mark.parametrize("interrupt", [True, False])
def test_real_append_indexes_failed_prefix_debt_before_graph(
    db_session, session_factory, project, monkeypatch, ledger, interrupt
):
    table, commit, _, _ = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    mapping = _mapping(
        db_session, table, property_provenance_mode="row", emit_identifier_claims=True
    )
    db_session.commit()
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain", lambda *a, **k: None
    )
    rows = [_row(1), _row(2)]
    rows_by_table = {table.id: rows}
    source = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    base, _ = commit("snapshot", rows)
    db_session.commit()
    first = _run(db_session, mapping, table, project, checkpoint=lambda: None)
    old = _publish(db_session, first)
    original_ids = db_session.exec(
        select(TabularPropertyIndexWorkEntity.entity_id)
        .where(col(TabularPropertyIndexWorkEntity.materialization_run_id) == first.id)
        .order_by(col(TabularPropertyIndexWorkEntity.entity_id))
    ).all()
    assert len(original_ids) == 2
    # Commit one real child page, then fail at the next page boundary.
    import backend.modules.ontology.tabular_mapping.property_index_runs as runs
    import backend.workers.tabular_property_index as worker

    monkeypatch.setattr(runs, "PROPERTY_INDEX_CHUNK_SIZE", 1)
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr(worker, "progress_session", session_factory)
    real_page = runs.property_index_entity_page

    def fail_second(session, run):
        if run.rows_processed == 1:
            raise RuntimeError("index interrupted after committed page")
        return real_page(session, run)

    if interrupt:
        monkeypatch.setattr(runs, "property_index_entity_page", fail_second)
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, old.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    if interrupt:
        with pytest.raises(RuntimeError, match="index interrupted"):
            execute_property_index_run(run_id=old.id, lease=_Lease(), lease_token=claim.lease_token)
        db_session.refresh(old)
        assert old.rows_processed == 1
        old.status = "failed"
        db_session.add(old)
        db_session.commit()
    else:
        execute_property_index_run(run_id=old.id, lease=_Lease(), lease_token=claim.lease_token)
        assert old.status == "completed"
    appended = _row(3)
    rows.append(appended)
    commit("append", [appended], base)
    db_session.commit()
    second = _run(db_session, mapping, table, project, checkpoint=lambda: None)
    assert second.execution_options["input_delta"]["selection_mode"] == "new_identities"
    assert second.execution_options["input_delta"]["baseline_run_id"] == str(first.id)
    child = _publish(db_session, second)
    assert child.rows_total == (3 if interrupt else 1)
    assert second.execution_options["property_index_work"]["selection"] == (
        "full" if interrupt else "delta"
    )
    assert first.execution_options[GRAPH_REFRESH_OPTION]["state"] == (
        "superseded" if interrupt else "enqueued"
    )
    monkeypatch.setattr(runs, "property_index_entity_page", real_page)
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert child.status == "completed"
    assert second.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"
    typed_ids = set(
        db_session.exec(
            select(OntologyPropertyValue.entity_id).where(
                col(OntologyPropertyValue.project_id) == project.id
            )
        ).all()
    )
    assert len(typed_ids) == 3 and set(original_ids) <= typed_ids
