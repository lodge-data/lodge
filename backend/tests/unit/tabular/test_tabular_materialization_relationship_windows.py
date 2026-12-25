"""Production row-loop contracts for bounded relationship target windows."""

from __future__ import annotations

import tracemalloc
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _EntityEndpointRef,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    aggregate_relationships,
    relationship_match_window,
    row_prefetch,
    row_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    rows as rows_module,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE,
)
from backend.modules.ontology.tabular_mapping.materialization.direct_target_window import (
    DirectTargetWindow,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_target_preload import (
    DIRECT_TARGET_PRELOAD_BYTE_BUDGET,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)


class _WindowCache(dict):
    def prefetch(self, _keys, source_rows=None) -> None:
        return None

    def release_window(self) -> None:
        return None

    def all_entities_owned_by_branch(self, _branch_id) -> bool:
        return False


def _run_rows(
    monkeypatch: pytest.MonkeyPatch,
    *,
    compiled: bool,
    materialize_one_row=None,
    scopes_out: list[tuple[str, list[int]]] | None = None,
) -> tuple[list[tuple[str, list[int]]], list[int]]:
    scopes = scopes_out if scopes_out is not None else []
    prior_starts: list[int] = []

    @contextmanager
    def scope(batch, **_kwargs):
        values = [int(row["id"]) for row in batch]
        scopes.append(("enter", values))
        try:
            yield
        finally:
            scopes.append(("release", values))

    def prior_rows(batch, *, start_index, **_kwargs):
        prior_starts.append(start_index)
        return []

    monkeypatch.setattr(row_prefetch, "direct_target_window_scope", scope)
    monkeypatch.setattr(row_prefetch, "prior_rows_for_window", prior_rows)
    monkeypatch.setattr(rows_module, "can_compile_new_bundled_rows", lambda **_kwargs: compiled)
    monkeypatch.setattr(
        rows_module.identifier_targets,
        "prepare",
        lambda *_a, **_k: ([], {}, SimpleNamespace(enabled=False, resolve=lambda *_a, **_k: {})),
    )
    monkeypatch.setattr(rows_module, "_ontology_source_column_names", lambda _table: [])
    monkeypatch.setattr(rows_module, "tabular_source_base", lambda *_args: {})
    monkeypatch.setattr(
        rows_module,
        "generated_entity_projection_column_values",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(rows_module, "compile_new_bundled_row", lambda **_kwargs: None)
    if materialize_one_row is not None:
        monkeypatch.setattr(rows_module, "_materialize_one_row", materialize_one_row)

    project_id = uuid.uuid4()
    mapping = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        mapping_config={},
    )
    datatable = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        columns=[{"name": "id", "type": "INT"}],
    )
    run = SimpleNamespace(id=uuid.uuid4())
    result = MaterializedRows(relationship_ledger_mode="bundled" if compiled else "compact")
    cache = _WindowCache()
    rows_module.materialize_rows(
        Mock(),
        rows=RowSource.from_list([{"id": value} for value in range(5)]),
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=MappingValidation(
            entity_type="thing",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
        ),
        tenant_id=None,
        actor_id=None,
        relationship_projection_enabled=False,
        lineage_emitter=Mock(),
        projection_envelope=Mock(project_branch_id=None),
        relationship_projection_envelope=Mock(),
        existing=cache,
        existing_entities_by_id=cache,
        relationship_cache=cache,
        relationship_contribution_ids={},
        resolved_relationship_mappings=[],
        write_batch_size=2,
        drain_batch=lambda _result: None,
        result=result,
    )
    return scopes, prior_starts


@pytest.mark.parametrize("compiled", [False, True])
def test_every_production_row_batch_prefetches_and_releases_targets(
    monkeypatch: pytest.MonkeyPatch,
    compiled: bool,
) -> None:
    scopes, prior_starts = _run_rows(
        monkeypatch,
        compiled=compiled,
        materialize_one_row=lambda *_args, **_kwargs: None,
    )

    assert scopes == [
        ("enter", [0, 1]),
        ("release", [0, 1]),
        ("enter", [2, 3]),
        ("release", [2, 3]),
        ("enter", [4]),
        ("release", [4]),
    ]
    assert prior_starts == ([] if compiled else [0, 2, 4])


def test_target_storage_failure_escapes_row_failure_sampling_and_releases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args, **_kwargs):
        raise RelationshipTargetResolutionError("scratch store failed")

    scopes: list[tuple[str, list[int]]] = []
    with pytest.raises(RelationshipTargetResolutionError, match="scratch store failed"):
        _run_rows(
            monkeypatch,
            compiled=False,
            materialize_one_row=fail,
            scopes_out=scopes,
        )

    assert scopes == [("enter", [0, 1]), ("release", [0, 1])]


def test_one_row_extreme_fanout_drains_bounded_match_windows_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window_size = 37
    fanout = 10_000

    class RelationshipCache(dict):
        peak = 0

        def prefetch(self, keys) -> None:
            self.peak = max(self.peak, len(keys))

        def release_keys(self, _keys) -> None:
            return None

    class ContributionCache(dict):
        peak = 0

        def prefetch_additional(self, keys):
            self.peak = max(self.peak, len(keys))
            return set(keys)

        def release_keys(self, _keys) -> None:
            return None

        def expect_new(self, _key) -> None:
            return None

    class Cursor:
        decoded = 0

        def record_batches(self, _row_index, *, batch_size=5_000):
            assert batch_size == 5_000
            for start in range(0, fanout, window_size):
                batch = []
                for index in range(start, min(start + window_size, fanout)):
                    self.decoded += 1
                    batch.append(
                        (
                            {"id": index},
                            _EntityEndpointRef(
                                id=uuid.uuid4(), project_id=project_id, tenant_id=None
                            ),
                            None,
                        )
                    )
                yield batch

    monkeypatch.setattr(relationship_match_window, "ExistingRelationshipCache", RelationshipCache)
    monkeypatch.setattr(
        relationship_match_window.relationship_contribution_cache,
        "RelationshipContributionIdCache",
        ContributionCache,
    )
    monkeypatch.setattr(row_relationships, "validated_datatable_row_locator", Mock())
    peak_pending = 0
    materialized = 0
    drain_count = 0
    drain_limit = 1_000

    def materialize(*_args, result, **_kwargs) -> None:
        nonlocal materialized, peak_pending
        materialized += 1
        result.pending_relationship_ids.add(uuid.uuid4())
        peak_pending = max(peak_pending, len(result.pending_relationship_ids))

    def drain(result: MaterializedRows) -> None:
        nonlocal drain_count
        drain_count += 1
        result.clear_pending_writes()

    monkeypatch.setattr(row_relationships, "_materialize_relationship_edge", materialize)
    monkeypatch.setattr(row_relationships, "_JOIN_DRAIN_ITEM_LIMIT", drain_limit)
    project_id = uuid.uuid4()
    relationship_cache = RelationshipCache()
    contribution_cache = ContributionCache()
    cursor = Cursor()
    relationship = {
        "relationship_type": "fanout",
        "source_columns": ["source_id"],
        "target_identity_columns": ["id"],
        "join_table_id": str(uuid.uuid4()),
    }
    row_relationships.materialize_row_relationships(
        Mock(),
        row={"source_id": "one"},
        row_index=0,
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=project_id),
        datatable=SimpleNamespace(id=uuid.uuid4(), live_transaction_id=None),
        run_id=uuid.uuid4(),
        entity=_EntityEndpointRef(id=uuid.uuid4(), project_id=project_id, tenant_id=None),
        row_key="source-row",
        identities={"source_id": "one"},
        validation=MappingValidation(
            entity_type="source",
            identity_columns=["source_id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[relationship],
        ),
        tenant_id=None,
        actor_id=None,
        lineage_emitter=Mock(),
        existing={},
        existing_entities_by_id={},  # type: ignore[arg-type]
        entity_projection_envelope=Mock(),
        relationship_projection_envelope=Mock(),
        source_row={"source_id": "one"},
        relationship_cache=relationship_cache,
        relationship_contribution_ids=contribution_cache,
        resolved_relationship_mappings=[
            _ResolvedRelationshipMapping(
                relationship=relationship,
                target_mapping=SimpleNamespace(id=uuid.uuid4(), datatable_id=uuid.uuid4()),
                target_entities_by_row_key={},
                join_targets=cursor,  # type: ignore[arg-type]
            )
        ],
        entity_created=False,
        entity_tabular_contribution_id=uuid.uuid4(),
        result=MaterializedRows(),
        drain_batch=drain,
    )
    assert cursor.decoded == materialized == fanout
    assert relationship_cache.peak <= window_size
    assert contribution_cache.peak <= window_size
    assert peak_pending <= drain_limit + window_size
    assert 1 < drain_count < fanout // window_size


def test_compiled_relationship_pass_keeps_large_direct_target_window_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_sizes: list[int] = []

    @contextmanager
    def scope(batch, **_kwargs):
        observed_sizes.append(len(batch))
        yield

    monkeypatch.setattr(aggregate_relationships, "direct_target_window_scope", scope)
    monkeypatch.setattr(aggregate_relationships, "_ontology_source_column_names", lambda _t: [])
    monkeypatch.setattr(
        aggregate_relationships, "compile_bundled_relationship_edges", lambda **_kwargs: None
    )
    ref = SimpleNamespace(entity=SimpleNamespace(id=uuid.uuid4()))
    monkeypatch.setattr(MaterializedRows, "entity_ref", lambda _self, _key: ref)
    monkeypatch.setattr(
        aggregate_relationships,
        "_source_row_keys_with_prepared_keys",
        lambda batch, **_kwargs: ({"row-key"}, ["row-key"] * len(batch)),
    )

    row_count = RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE + 1
    rows = RowSource(
        count=row_count,
        factory=lambda: ({"id": index} for index in range(row_count)),
    )
    datatable = SimpleNamespace(id=uuid.uuid4())
    validation = MappingValidation(
        entity_type="thing",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
    )

    aggregate_relationships.compile_aggregate_relationship_rows(
        Mock(),
        rows=rows,
        mapping=SimpleNamespace(id=uuid.uuid4()),
        datatable=datatable,
        validation=validation,
        projection_envelope=Mock(),
        relationship_projection_envelope=Mock(),
        resolved_relationship_mappings=[],
        result=MaterializedRows(relationship_ledger_mode="bundled"),
        progress_callback=None,
        write_batch_size=10_000,
        drain_batch=lambda _result: None,
        relationship_write_batch_size=RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE,
    )

    assert observed_sizes == [RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE, 1]


def test_large_direct_target_window_peak_stays_under_preload_memory_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock()
    session.get_bind.return_value.dialect.name = "postgresql"
    target_mapping = SimpleNamespace(
        datatable_id=uuid.uuid4(),
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )
    cache = DirectTargetWindow(
        session,
        target_mapping=target_mapping,
        tenant_id=None,
        project_id=target_mapping.project_id,
        target_identity_columns=["id"],
        target_mapping_ids=[target_mapping.id],
    )
    identities = {(f"target-{index}",) for index in range(RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE)}

    def load_targets(row_keys: set[str]):
        return {
            row_key: _EntityEndpointRef(
                id=uuid.uuid4(), project_id=target_mapping.project_id, tenant_id=None
            )
            for row_key in row_keys
        }

    monkeypatch.setattr(cache, "_load_postgresql", load_targets)
    tracemalloc.start()
    try:
        cache.prefetch(identities)
        _current, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        cache.release_window()
        tracemalloc.stop()

    assert peak_bytes < DIRECT_TARGET_PRELOAD_BYTE_BUDGET
