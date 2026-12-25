"""Affected-identity runs supersede single-valued targets like full runs do."""
# ruff: noqa: F811

from __future__ import annotations

import pytest
from sqlalchemy import text

from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.tabular_mapping.materialization import (
    batching,
    input_plan,
    latest_relationship_rows,
    native_store,
    selected_source,
)
from backend.tests.integration.tabular.materialization_lifecycle_support import _run
from backend.tests.integration.tabular.relationship_row_mode_support import _custom_mapping
from backend.tests.integration.tabular.test_tabular_materialization_incremental_lifecycle import (
    _physical,
    _row,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _seed_relationship_type,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


def _edges(session, project_id):
    return sorted(
        session.execute(
            text(
                "SELECT source.canonical_name, target.canonical_name, "
                "edge.valid_from::date::text FROM ontology_relationship_edges edge "
                "JOIN entities source ON source.id = edge.from_entity_id "
                "JOIN entities target ON target.id = edge.to_entity_id "
                "WHERE edge.project_id = :project AND edge.relationship_type = 'account_in_region'"
            ),
            {"project": project_id},
        ).tuples()
    )


@pytest.mark.parametrize("ledger_mode", ["bundled", "compact"])
def test_affected_identity_run_supersedes_single_valued_target(
    db_session, project, monkeypatch, ledger, ledger_mode
):
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(latest_relationship_rows, "_FREE_RESERVE_BYTES", 32 * 1024 * 1024)
    # The time-series cache rebuild runs after relationships and holds its own
    # 2 GiB free-space floor; edges do not depend on it.
    monkeypatch.setattr(
        batching.MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None
    )
    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    _seed_entity_type(db_session, project, "region")
    # Seeded as many_to_one: one region per account and observation date.
    _seed_relationship_type(
        db_session,
        project,
        name="account_in_region",
        from_entity_type="account",
        to_entity_type="region",
    )
    regions = _datatable(
        db_session,
        project,
        name="Regions",
        columns=_columns("region"),
        pk_columns=["region"],
        row_count=2,
    )
    region_mapping = _custom_mapping(
        db_session,
        regions,
        {
            "entity_type": "region",
            "identity_columns": ["region"],
            "name_column": "region",
            "property_mappings": [],
            "relationship_mappings": [],
            "property_provenance_mode": "row",
            "schema_fingerprint": tabular_mapping.schema_fingerprint(regions),
        },
    )
    mapping = _mapping(db_session, table, property_provenance_mode="row")
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": "time_series",
        "property_mappings": [
            p for p in mapping.mapping_config["property_mappings"] if p["column"] != "tier"
        ],
        "time_series_properties": [
            {
                "property": "score",
                "timestamp_column": "observed_at",
                "value_column": "tier",
                "value_type": "number",
            }
        ],
        "relationship_mappings": [
            {
                "relationship_type": "account_in_region",
                "source_columns": ["region"],
                "target_mapping_id": str(region_mapping.id),
                "target_identity_columns": ["region"],
                "target_entity_type": "region",
            }
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    rows_by_table = {
        table.id: [_row(1), _row(2)],
        regions.id: [{"region": "NA"}, {"region": "EU"}],
    }
    source = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    _run(db_session, region_mapping, regions, project)
    base, _ = commit("snapshot", rows_by_table[table.id])
    db_session.commit()
    _run(db_session, mapping, table, project)
    assert _edges(db_session, project.id) == [
        ("Account 1", "NA", "2026-01-01"),
        ("Account 2", "NA", "2026-01-01"),
    ]
    preserved = _physical(db_session, project.id, 1)

    # A newer snapshot of Account 2's same observation moves it to EU.
    newer = _row(2, region="EU")
    commit("append", [newer], base)
    rows_by_table[table.id].append(newer)
    db_session.commit()
    run = _run(db_session, mapping, table, project)

    assert run.execution_options["input_delta"]["selection_mode"] == "affected_identities"
    assert run.execution_options["input_delta"]["selected_source_rows"] == 2
    assert _edges(db_session, project.id) == [
        ("Account 1", "NA", "2026-01-01"),
        ("Account 2", "EU", "2026-01-01"),
    ]
    assert _physical(db_session, project.id, 1) == preserved
    expected = _edges(db_session, project.id)
    _run(db_session, mapping, table, project, force=True)
    assert _edges(db_session, project.id) == expected
