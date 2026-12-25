"""Actual native spool/join/fold/drain progress and cancellation regression."""

import uuid
from types import SimpleNamespace

import pyarrow as pa
import pytest

from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    native_aggregate_relationships as native,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets_tally import (
    UnresolvedTargetTally,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.mark.parametrize(
    "cancel_stage", [None, "matching_relationship_sources", "saving_relationship_observations"]
)
def test_native_pipeline_reports_current_phase_through_source_probes(monkeypatch, cancel_stage):
    table = pa.table({"id": [str(index) for index in range(5001)], "target": ["target"] * 5001})
    reports = []

    def report(stage, current, total):
        reports.append((stage, current, total))
        if stage == cancel_stage and sum(item[0] == stage for item in reports) > 1:
            raise RuntimeError("operator cancelled")

    rows = RowSource.from_stream(
        TieredRowStream(
            columns=table.column_names,
            source="transaction",
            row_count=5001,
            iter_batches=lambda: iter([table.to_pylist()]),
            iter_arrow_columns=lambda columns: iter([table.select(columns)]),
        ),
        stage=lambda: "folding_time_series_values",
        progress_callback=report,
        suspend_progress=lambda: True,
    )
    stores = []
    original = native.NativeReductionStore

    def store_factory(*args, **kwargs):
        store = original(*args, **kwargs)
        stores.append(store)
        return store

    monkeypatch.setattr(native, "NativeReductionStore", store_factory)

    def source_dimension(store, **kwargs):
        kwargs["source_rows"].probe()
        store.execute(
            "CREATE TABLE lodge_source_entities AS SELECT id, id row_key, "
            "uuid() source_entity_id FROM lodge_source"
        )
        return 5001

    def target_dimension(store, **kwargs):
        kwargs["source_rows"].probe()
        store.execute(
            "CREATE TABLE lodge_targets_0 AS SELECT 'target' AS \"target\", uuid() target_entity_id"
        )

    monkeypatch.setattr(
        native.native_relationship_dimensions, "create_source_entities", source_dimension
    )
    monkeypatch.setattr(native.native_relationship_dimensions, "create_targets", target_dimension)
    result = SimpleNamespace(
        scratch=object(),
        unresolved_targets=UnresolvedTargetTally(),
        pending_tabular_relationship_bundle_values=[],
        pending_relationship_ids=set(),
        observe_relationship_id=lambda _: None,
    )
    drained = []

    def drain(current):
        drained.extend(current.pending_tabular_relationship_bundle_values)
        current.pending_tabular_relationship_bundle_values.clear()
        rows.probe()
        assert reports[-1][0] == "saving_relationship_observations"
        assert reports[-1][2] is None

    def compile_rows():
        return native.compile_native_aggregate_relationship_rows(
            rows=rows,
            mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
            validation=MappingValidation(
                entity_type="source",
                identity_columns=["id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[],
            ),
            projection_envelope=SimpleNamespace(run_id=uuid.uuid4()),
            relationship_projection_envelope=SimpleNamespace(
                run_id=uuid.uuid4(), tenant_id=None, project_branch_id=None
            ),
            resolved_relationship_mappings=[
                SimpleNamespace(
                    join_targets=None,
                    relationship={
                        "source_columns": ["target"],
                        "relationship_type": "related",
                        "target_identity_columns": ["id"],
                    },
                )
            ],
            result=result,
            progress_callback=report,
            drain_batch=drain,
        )

    if cancel_stage:
        with pytest.raises(RuntimeError, match="operator cancelled"):
            compile_rows()
    else:
        assert compile_rows()
        assert {stage for stage, _, _ in reports} == {
            "preparing_relationship_records",
            "matching_relationship_sources",
            "checking_relationship_source_coverage",
            "matching_relationship_targets",
            "linking_relationship_records",
            "checking_relationship_values",
            "consolidating_relationship_values",
            "saving_relationship_observations",
            "projecting_relationships",
        }
        saved = [
            (current, total)
            for stage, current, total in reports
            if stage == "saving_relationship_observations"
        ]
        assert (5000, None) in saved
        assert saved[-1] == (5001, None)
        assert [count for count, _ in saved] == sorted(count for count, _ in saved)
        assert sum(len(bundle["relationship_ids"]) for bundle in drained) == 5001
    assert all(store._closed for store in stores)
    assert "folding_time_series_values" not in {stage for stage, _, _ in reports}
    rows.probe()
    assert reports[-1] == ("folding_time_series_values", None, 5001)
