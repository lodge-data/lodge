"""Real transaction deltas preserve untouched ontology facts through full closeout."""
# ruff: noqa: F811

from __future__ import annotations

import copy

import pytest
from sqlalchemy import text
from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.tabular_mapping.materialization import input_plan, selected_source
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.integration.tabular.materialization_lifecycle_support import _run
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _mapping,
    _seed_entity_type,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


def _row(key, region="NA", date="2026-01-01"):
    return {
        "account_id": f"https://openalex.org/W{key}",
        "account_name": f"Account {key}",
        "region": region,
        "tier": "1",
        "observed_at": date,
    }


def _physical(session, project_id, identity):
    entity_id = session.scalar(
        select(Entity.id).where(
            col(Entity.project_id) == project_id,
            col(Entity.canonical_name) == f"Account {identity}",
        )
    )
    state = {}
    for table in (
        "entities",
        "entity_tabular_contributions",
        "entity_identifier_claims",
        "entity_timeseries_source_refs",
    ):
        column = "id" if table == "entities" else "entity_id"
        state[table] = list(
            session.execute(
                text(
                    f"SELECT ctid::text, to_jsonb(t) FROM {table} t "
                    f"WHERE {column}=:entity ORDER BY id"
                ),
                {"entity": entity_id},
            ).tuples()
        )
    state["bundles"] = list(
        session.execute(
            text(
                "SELECT ctid::text, to_jsonb(t) FROM tabular_relationship_bundles t "
                "WHERE source_entity_id=:entity ORDER BY bundle_id"
            ),
            {"entity": entity_id},
        ).tuples()
    )
    return state


def _facts(session, project_id):
    session.expire_all()
    return {
        e.canonical_name: {k: v for k, v in (e.properties or {}).items() if k != "_tabular"}
        for e in session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project_id,
                col(Entity.archived_at).is_(None),
                col(Entity.entity_type) == "account",
            )
        )
    }


def _edges(session, mapping):
    return sorted(
        session.execute(
            text(
                "SELECT source.canonical_name, target.canonical_name, 0 "
                "FROM tabular_relationship_assertions assertion "
                "JOIN entity_tabular_contributions contribution "
                "ON contribution.id=assertion.entity_tabular_contribution_id "
                "JOIN entity_relationships relationship_row "
                "ON relationship_row.id=assertion.relationship_id "
                "JOIN entities source ON source.id=relationship_row.from_entity_id "
                "JOIN entities target ON target.id=relationship_row.to_entity_id "
                "WHERE contribution.mapping_id=:mapping"
            ),
            {"mapping": mapping.id},
        ).tuples()
    )


@pytest.mark.parametrize("pipeline_context", [False, True])
@pytest.mark.parametrize("aggregation", ["row_per_entity", "latest_per_identity", "time_series"])
def test_incremental_append_update_delete_matches_full_recompute(
    db_session,
    project,
    monkeypatch,
    ledger,
    aggregation,
    pipeline_context,
):
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    mapping = _mapping(
        db_session, table, property_provenance_mode="row", emit_identifier_claims=True
    )
    extra = {"aggregation": aggregation}
    if aggregation == "latest_per_identity":
        extra["latest_recency_column"] = "observed_at"
    elif aggregation == "time_series":
        extra["property_mappings"] = [
            value
            for value in mapping.mapping_config["property_mappings"]
            if value["column"] != "tier"
        ]
        extra["time_series_properties"] = [
            {
                "property": f"score_{shadow}",
                "timestamp_column": "observed_at",
                "value_column": "tier",
                "value_type": "number",
                "shadow": shadow,
            }
            for shadow in ["latest", "mean"]
        ]
    mapping.mapping_config = {**mapping.mapping_config, **extra}
    db_session.add(mapping)
    db_session.commit()
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    rows = [_row(1), _row(2), _row(3)]
    rows_by_table = {table.id: rows}
    source = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    from backend.tests.integration.tabular.relationship_row_mode_support import _custom_mapping
    from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (  # noqa: E501
        _seed_relationship_type,
    )

    _seed_entity_type(db_session, project, "region")
    _seed_relationship_type(
        db_session,
        project,
        name="account_in_region",
        from_entity_type="account",
        to_entity_type="region",
    )
    target_table = _datatable(
        db_session,
        project,
        name="Regions",
        columns=_columns("region"),
        pk_columns=["region"],
        row_count=2,
    )
    target_mapping = _custom_mapping(
        db_session,
        target_table,
        {
            "entity_type": "region",
            "identity_columns": ["region"],
            "name_column": "region",
            "property_mappings": [],
            "relationship_mappings": [],
            "property_provenance_mode": "row",
            "schema_fingerprint": tabular_mapping.schema_fingerprint(target_table),
        },
    )
    rows_by_table[target_table.id] = [{"region": "NA"}, {"region": "EU"}]
    _run(db_session, target_mapping, target_table, project, pipeline_context=pipeline_context)
    mapping.mapping_config = {
        **mapping.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "account_in_region",
                "source_columns": ["region"],
                "target_mapping_id": str(target_mapping.id),
                "target_identity_columns": ["region"],
                "target_entity_type": "region",
            }
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    base, base_file = commit("snapshot", rows)
    db_session.commit()
    first = _run(db_session, mapping, table, project, pipeline_context=pipeline_context)
    preserved = _physical(db_session, project.id, 1)
    appended = _row(4)
    append, _ = commit("append", [appended], base)
    rows.append(appended)
    db_session.commit()
    second = _run(db_session, mapping, table, project, pipeline_context=pipeline_context)
    assert second.execution_options["input_delta"]["baseline_run_id"] == str(first.id)
    assert second.execution_options["input_delta"]["selection_mode"] == "new_identities"
    assert second.execution_options["input_delta"]["selected_source_rows"] == 1
    assert _physical(db_session, project.id, 1) == preserved
    if pipeline_context:
        assert (
            first.execution_options["materialization_context"]["managed_pipeline_run_id"]
            != second.execution_options["materialization_context"]["managed_pipeline_run_id"]
        )
        from backend.modules.ontology.projection.async_runs import enqueue_materialization_run

        next_context = dict(second.execution_options["materialization_context"])
        next_context["managed_pipeline_run_id"] = "a0000154-0000-4000-a000-000000000154"
        next_context["producer_id"] = next_context["managed_pipeline_run_id"]
        next_context["managed_pipeline_run_node_id"] = "cccccccc-0000-4000-8000-000000000017"
        unchanged = enqueue_materialization_run(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            trigger_kind="pipeline",
            materialization_context=next_context,
        )
        assert unchanged.id == second.id
        assert _physical(db_session, project.id, 1) == preserved
    replacement = {**_row(2, "EU", "2026-01-02"), "tier": "9"}
    commit("upsert", [replacement], append, vectors=[(base_file.id, 1), (base_file.id, 2)])
    rows_by_table[table.id] = [rows[0], appended, replacement]
    db_session.commit()
    third = _run(db_session, mapping, table, project, pipeline_context=pipeline_context)
    assert third.execution_options["input_delta"]["selection_mode"] == ("direct_identities")
    assert third.execution_options["input_delta"]["selected_source_rows"] == 1
    assert _physical(db_session, project.id, 1) == preserved
    incremental_edges = _edges(db_session, mapping)
    assert incremental_edges == [
        ("Account 1", "NA", 0),
        ("Account 2", "EU", 0),
        ("Account 4", "NA", 0),
    ]
    incremental_facts = copy.deepcopy(_facts(db_session, project.id))
    assert set(incremental_facts) == {"Account 1", "Account 2", "Account 4"}
    _run(db_session, mapping, table, project, force=True, pipeline_context=pipeline_context)
    assert _facts(db_session, project.id) == incremental_facts
    assert _edges(db_session, mapping) == incremental_edges

    # A replacement has no affected-row scope: its removed identity must also
    # lose its active claim, even after the contribution FK is set to NULL.
    rows_by_table[table.id] = [rows[0], replacement]
    commit("snapshot", rows_by_table[table.id])
    db_session.commit()
    _run(db_session, mapping, table, project, pipeline_context=pipeline_context)
    from backend.models.knowledge.identity_resolution import EntityIdentifierClaim

    active = list(
        db_session.scalars(
            select(EntityIdentifierClaim).where(
                col(EntityIdentifierClaim.project_id) == project.id,
                col(EntityIdentifierClaim.revoked_at).is_(None),
                EntityIdentifierClaim.metadata_json["mapping_id"].astext == str(mapping.id),
            )
        )
    )
    assert {claim.raw_value for claim in active} == {_row(1)["account_id"], _row(2)["account_id"]}


def test_append_retry_keeps_selection_after_partial_contribution_commit(
    db_session,
    project,
    monkeypatch,
    ledger,
):
    from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor
    from backend.modules.ontology.tabular_mapping.materialization import core

    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    mapping = _mapping(
        db_session, table, property_provenance_mode="row", emit_identifier_claims=True
    )
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    rows = [_row(1)]
    source = fake_arrow_open_row_stream_by_table({table.id: rows})
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    base, _ = commit("snapshot", rows)
    db_session.commit()
    _run(db_session, mapping, table, project)
    preserved = _physical(db_session, project.id, 1)
    added = [_row(2), _row(3), _row(4)]
    tx, _ = commit("append", added, base)
    rows.extend(added)
    db_session.commit()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=project.owner_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=tx.id,
        execution_options={},
        status="running",
    )
    db_session.add(run)
    db_session.commit()
    run_id = run.id

    class Interrupted(RuntimeError):
        pass

    committed = False

    def checkpoint():
        nonlocal committed
        cursor = db_session.get(TabularMaterializationRunCursor, run_id)
        if cursor is not None and cursor.rows_committed:
            if committed:
                raise Interrupted("after first durable append batch")
            committed = True
        db_session.commit()

    with pytest.raises(Interrupted):
        tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            existing_run=run,
            phase_checkpoint=checkpoint,
        )
    db_session.rollback()
    db_session.refresh(run)
    assert run.execution_options["input_delta"]["selection_mode"] == "new_identities"
    cursor = db_session.get(TabularMaterializationRunCursor, run_id)
    assert cursor.rows_committed == 2
    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=run,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()
    assert completed.status == "completed"
    assert completed.execution_options["input_delta"]["selection_mode"] == "new_identities"
    assert _physical(db_session, project.id, 1) == preserved
    assert set(_facts(db_session, project.id)) == {f"Account {i}" for i in range(1, 5)}


@pytest.mark.parametrize("aggregation", ["latest_per_identity", "time_series"])
def test_incremental_history_append_winner_delete_and_empty_selection(
    db_session,
    project,
    monkeypatch,
    ledger,
    aggregation,
):
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.modules.ontology.tabular_mapping.materialization import native_store

    table, commit, blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier", "observed_at")
    table.pk_columns = ["account_id"]
    _seed_entity_type(db_session, project, "account")
    mapping = _mapping(
        db_session, table, property_provenance_mode="row", emit_identifier_claims=True
    )
    config = {**mapping.mapping_config, "aggregation": aggregation}
    if aggregation == "latest_per_identity":
        config["latest_recency_column"] = "observed_at"
    else:
        config["property_mappings"] = [
            p for p in config["property_mappings"] if p["column"] != "tier"
        ]
        config["time_series_properties"] = [
            {
                "property": f"score_{shadow}",
                "timestamp_column": "observed_at",
                "value_column": "tier",
                "value_type": "number",
                "shadow": shadow,
            }
            for shadow in ["latest", "count", "sum", "mean"]
        ]
    mapping.mapping_config = config
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    unchanged = _row(1)
    oldest = _row(2, date="2026-01-01")
    winner = {**_row(2, date="2026-01-03"), "tier": "3"}
    middle = {**_row(2, date="2026-01-02"), "tier": "2"}
    rows_by_table = {table.id: [unchanged, winner, oldest]}
    source = fake_arrow_open_row_stream_by_table(rows_by_table)
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    base, base_file = commit("snapshot", rows_by_table[table.id])
    db_session.commit()
    _run(db_session, mapping, table, project)
    preserved = _physical(db_session, project.id, 1)
    append, append_file = commit("append", [middle], base)
    rows_by_table[table.id].append(middle)
    db_session.commit()
    observed = _run(db_session, mapping, table, project)
    assert observed.execution_options["input_delta"]["selection_mode"] == "affected_identities"
    assert observed.execution_options["input_delta"]["selected_source_rows"] == 3
    facts = _facts(db_session, project.id)["Account 2"]
    if aggregation == "latest_per_identity":
        assert facts["tier"] == "3"
    else:
        assert (float(facts["score_latest"]), facts["score_count"], facts["score_sum"]) == (3, 3, 6)
        assert facts["score_mean"] == 2
    assert _physical(db_session, project.id, 1) == preserved

    def delete_only(parent, vectors):
        tx, _ = commit("upsert", [], parent, vectors=vectors)
        # The generic reader fixture's empty schema is id/value; this source keeps its schema.
        pq.write_table(
            pa.Table.from_pylist([], schema=pa.Table.from_pylist([unchanged]).schema),
            blobs[tx.parquet_object_key],
        )
        return tx

    removed_winner = delete_only(append, [(base_file.id, 1)])
    rows_by_table[table.id] = [unchanged, oldest, middle]
    db_session.commit()
    after_delete = _run(db_session, mapping, table, project)
    assert after_delete.execution_options["input_delta"]["selected_source_rows"] == 2
    facts = _facts(db_session, project.id)["Account 2"]
    if aggregation == "latest_per_identity":
        assert facts["tier"] == "2"
    else:
        assert (float(facts["score_latest"]), facts["score_count"], facts["score_sum"]) == (2, 2, 3)
        assert facts["score_mean"] == 1.5
    assert _physical(db_session, project.id, 1) == preserved
    delete_only(removed_winner, [(base_file.id, 2), (append_file.id, 0)])
    rows_by_table[table.id] = [unchanged]
    db_session.commit()
    empty = _run(db_session, mapping, table, project)
    assert empty.execution_options["input_delta"]["selected_source_rows"] == 0
    assert set(_facts(db_session, project.id)) == {"Account 1"}
    assert _physical(db_session, project.id, 1) == preserved
    if aggregation == "time_series":
        assert (
            db_session.scalar(
                text(
                    "SELECT source_count FROM entity_timeseries_source_ref_coverage "
                    "WHERE mapping_id=:mapping"
                ),
                {"mapping": mapping.id},
            )
            == 1
        )
        assert (
            db_session.scalar(
                text(
                    "SELECT count(*) FROM entity_timeseries_source_refs WHERE mapping_id=:mapping"
                ),
                {"mapping": mapping.id},
            )
            == 1
        )
    expected = _facts(db_session, project.id)
    _run(db_session, mapping, table, project, force=True)
    assert _facts(db_session, project.id) == expected
