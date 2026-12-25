"""Persisted phase progress counts representatives separately from raw observations."""

from __future__ import annotations

import uuid

import pytest

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.projection.async_runs import (
    MaterializationProgress,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization import batching_finalization, core
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.timeseries.cache_write import CacheBuildResult
from backend.tests.integration.tabular.materialization_lifecycle_support import _run
from backend.tests.integration.tabular.relationship_row_mode_support import _custom_mapping
from backend.tests.integration.misc.roster_scale_helpers import claim_run, complete_claimed_run
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _seed_relationship_type,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("aggregation", ["time_series", "latest_per_identity", "row_per_entity"])
def test_persisted_entity_and_relationship_phase_totals(
    db_session, session_factory, project, monkeypatch, aggregation
):
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    monkeypatch.setattr(core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 1)
    for name in ("account", "region"):
        _seed_entity_type(db_session, project, name)
    _seed_relationship_type(
        db_session,
        project,
        name="account_in_region",
        from_entity_type="account",
        to_entity_type="region",
    )
    observations = 1 if aggregation == "row_per_entity" else 3
    rows = [
        {"key": str(key), "region": "NA", "date": f"2026-01-0{day}", "value": str(day)}
        for day in range(1, observations + 1)
        for key in range(2)
    ]
    table = _datatable(
        db_session,
        project,
        name="Observations",
        columns=_columns("key", "region", "date", "value"),
        row_count=len(rows),
    )
    if aggregation == "time_series":
        transaction = DataTableTransaction(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            transaction_type="snapshot",
            parquet_object_key=f"tests/{table.id}.parquet",
            row_count=len(rows),
            committed_at=utcnow(),
            idempotency_key=str(uuid.uuid4()),
        )
        db_session.add(transaction)
        db_session.flush()
        table.live_transaction_id = transaction.id
        db_session.add(table)
        db_session.commit()
        # This test observes phase totals; cache rebuilding is covered separately.
        monkeypatch.setattr(
            batching_finalization,
            "rebuild_cache_for_mapping",
            lambda *args, **kwargs: CacheBuildResult(
                rows_written=0,
                observations=0,
                refs_without_rows=0,
                source_transaction_id=transaction.id,
            ),
        )
    targets = _datatable(
        db_session, project, name="Regions", columns=_columns("region"), row_count=1
    )
    source = fake_arrow_open_row_stream_by_table({table.id: rows, targets.id: [{"region": "NA"}]})
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    target_mapping = _custom_mapping(
        db_session,
        targets,
        {
            "entity_type": "region",
            "identity_columns": ["region"],
            "name_column": "region",
            "property_provenance_mode": "row",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": tabular_mapping.schema_fingerprint(targets),
        },
    )
    _run(db_session, target_mapping, targets, project)
    config = {
        "entity_type": "account",
        "identity_columns": ["key"],
        "name_column": "key",
        "aggregation": aggregation,
        "property_provenance_mode": "row",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "account_in_region",
                "source_columns": ["region"],
                "target_mapping_id": str(target_mapping.id),
                "target_identity_columns": ["region"],
                "target_entity_type": "region",
                "valid_from_column": "date",
            }
        ],
        "schema_fingerprint": tabular_mapping.schema_fingerprint(table),
    }
    if aggregation == "time_series":
        config["time_series_properties"] = [
            {
                "property": "score",
                "value_column": "value",
                "timestamp_column": "date",
                "value_type": "number",
                "shadow": "mean",
            }
        ]
    elif aggregation == "latest_per_identity":
        config["latest_recency_column"] = "date"
    mapping = _custom_mapping(db_session, table, config)
    queued = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    run_id = queued.id
    db_session.commit()
    claimed, token = claim_run(db_session, session_factory, run_id)
    writer = MaterializationProgress(session_factory, run_id=run_id, lease_token=token)
    persisted = []

    def report(stage, done, total):
        writer.report(stage, done, total)
        with session_factory() as side:
            current = side.get(TabularOntologyMaterializationRun, run_id)
            assert current is not None
            persisted.append(dict(current.phase_progress or {}))

    terminal = MaterializationTerminalState()
    run = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=claimed,
        progress_callback=report,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=terminal,
        include_inferred_relationships=False,
    )
    completed = complete_claimed_run(db_session, run, token, terminal)
    entity_phases = [p for p in persisted if p.get("stage") == "persisting_entities"]
    assert entity_phases
    assert {p["total"] for p in entity_phases} == {2}
    assert any(p["completed"] == 2 for p in entity_phases)
    if aggregation != "row_per_entity":
        relationship_phases = [p for p in persisted if p.get("stage") == "projecting_relationships"]
        assert relationship_phases
        expected_relationship_rows = len(rows) if aggregation == "time_series" else 2
        completed_relationship_phases = [p for p in relationship_phases if p["total"] is not None]
        assert any(
            p["total"] == expected_relationship_rows
            and p["completed"] == expected_relationship_rows
            for p in completed_relationship_phases
        )
    assert completed.entity_count == 2
    expected_terminal_rows = 2 if aggregation == "latest_per_identity" else len(rows)
    assert completed.row_count == expected_terminal_rows
    assert completed.rows_total == expected_terminal_rows
    assert completed.rows_processed == expected_terminal_rows
