"""Complete time-series materialization across the relationship chunk boundary."""

import pytest
from sqlalchemy import text

import backend.modules.ontology.tabular_mapping as service
import backend.modules.ontology.tabular_mapping.materialization.existing_state as existing_state
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table


def _relationship_fold_rows(plan):
    rows = 0
    if any("relationship_id" in key for key in plan.get("Group Key", [])):
        rows = plan["Actual Rows"] * plan["Actual Loops"]
    return rows + sum(_relationship_fold_rows(child) for child in plan.get("Plans", []))


def test_time_series_materialization_publishes_and_replays_all_relationship_chunks(
    db_session, project, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    # This scenario supplies rows directly; it has no persisted source transaction
    # for the separate time-series cache rebuild.
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)
    monkeypatch.setattr(existing_state, "LARGE_MATERIALIZATION_ROWS", 1)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["source", "target"],
        relationship_types=[("references", "source", "target")],
        # One source entity fans out to every target in one snapshot, which
        # only a multi-valued type keeps.
        cardinalities={"references": "many_to_many"},
    )
    target = _datatable(
        db_session,
        project,
        name="Targets",
        columns=_columns("target_id"),
        pk_columns=["target_id"],
        row_count=5001,
    )
    source = _datatable(
        db_session,
        project,
        name="Sources",
        columns=_columns("source_id", "target_id", "observed_at", "measurement"),
        pk_columns=["source_id", "target_id"],
        row_count=5001,
    )
    target_mapping = _mapping(
        db_session,
        target,
        entity_type="target",
        identity_columns=["target_id"],
        name_column="target_id",
    )
    source_mapping = _mapping(
        db_session,
        source,
        entity_type="source",
        identity_columns=["source_id"],
        name_column="source_id",
        relationship_mappings=[
            {
                "relationship_type": "references",
                "source_columns": ["target_id"],
                "target_mapping_id": str(target_mapping.id),
                "target_identity_columns": ["target_id"],
                "target_entity_type": "target",
            }
        ],
    )
    source_mapping.mapping_config = {
        **source_mapping.mapping_config,
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": "measurement",
                "timestamp_column": "observed_at",
                "value_column": "measurement",
                "value_type": "number",
            }
        ],
        "property_provenance_mode": "row",
    }
    target_mapping.mapping_config = {
        **target_mapping.mapping_config,
        "property_provenance_mode": "row",
    }
    db_session.add_all([source_mapping, target_mapping])
    db_session.commit()
    monkeypatch.setattr(
        service,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table(
            {
                target.id: [{"target_id": f"t{index}"} for index in range(5001)],
                source.id: [
                    {
                        "source_id": "one",
                        "target_id": f"t{index}",
                        "observed_at": "2026-01-01",
                        "measurement": "1",
                    }
                    for index in range(5001)
                ],
            }
        ),
    )
    target_run = service.materialize_tabular_ontology_mapping(
        db_session,
        mapping=target_mapping,
        datatable=target,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        include_inferred_relationships=False,
    )
    assert target_run.status == "completed", target_run.failures
    assert target_run.entity_count == 5001
    snapshots = []
    for _ in range(2):
        run = service.materialize_tabular_ontology_mapping(
            db_session,
            mapping=source_mapping,
            datatable=source,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            include_inferred_relationships=False,
        )
        assert run.status == "completed", run.failures
        assert run.entity_count == 1
        chunks = db_session.execute(
            text(
                "SELECT chunk_ordinal, cardinality(relationship_ids) "
                "FROM tabular_relationship_bundles "
                "WHERE mapping_id=:mapping_id ORDER BY chunk_ordinal"
            ),
            {"mapping_id": source_mapping.id},
        ).all()
        assert (run.relationship_count, chunks) == (5001, [(0, 5000), (1, 1)])
        edge_query = text(
            "SELECT id, from_entity_id, to_entity_id FROM ontology_relationship_edges "
            "WHERE project_id=:project_id AND relationship_type='references' ORDER BY id"
        )
        plan = db_session.execute(
            text("EXPLAIN (ANALYZE, FORMAT JSON) " + str(edge_query)),
            {"project_id": project.id},
        ).scalar_one()[0]["Plan"]
        assert _relationship_fold_rows(plan) <= 5001
        edges = db_session.execute(edge_query, {"project_id": project.id}).all()
        evidence = db_session.execute(
            text(
                "SELECT id, relationship_id, from_entity_id, to_entity_id, evidence_locator "
                "FROM ontology_relationship_evidence WHERE project_id=:project_id "
                "AND source_asset_id=:source_id ORDER BY id"
            ),
            {"project_id": project.id, "source_id": source.id},
        ).all()
        assert len(edges) == len(evidence) == 5001
        assert len({edge.to_entity_id for edge in edges}) == 5001
        assert {row.relationship_id for row in evidence} == {edge.id for edge in edges}
        assert all(row.evidence_locator["cell"]["column"] == "target_id" for row in evidence)
        snapshots.append((edges, evidence))
    assert snapshots[0] == snapshots[1]
