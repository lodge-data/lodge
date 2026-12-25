"""Aggregate source references remain batch-bounded across persistence drains."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation, _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization import aggregate_relationships
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    RelationshipWindowKeys,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


@pytest.mark.parametrize("compiled", [False, True])
@pytest.mark.parametrize("mid_batch_drain", [False, True])
def test_aggregate_relationship_pass_scopes_every_batch(
    monkeypatch: pytest.MonkeyPatch,
    compiled: bool,
    mid_batch_drain: bool,
) -> None:
    scopes: list[tuple[str, list[int]]] = []

    @contextmanager
    def scope(batch, **_kwargs):
        values = [int(row["id"]) for row in batch]
        scopes.append(("enter", values))
        try:
            yield
        finally:
            scopes.append(("release", values))

    monkeypatch.setattr(aggregate_relationships, "direct_target_window_scope", scope)
    monkeypatch.setattr(aggregate_relationships, "_ontology_source_column_names", lambda _t: [])
    monkeypatch.setattr(
        aggregate_relationships, "compile_bundled_relationship_edges", lambda **_k: None
    )
    monkeypatch.setattr(
        aggregate_relationships,
        "_relationship_keys_for_batch",
        lambda *_a, **_k: RelationshipWindowKeys(set(), set()),
    )
    monkeypatch.setattr(
        aggregate_relationships, "materialize_row_relationships", lambda *_a, **_k: None
    )
    datatable = SimpleNamespace(id=uuid.uuid4())
    mapping = SimpleNamespace(id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4())
    validation = MappingValidation(
        entity_type="thing",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
    )
    source_rows = [{"id": value} for value in range(5)]
    result = MaterializedRows(relationship_ledger_mode="bundled" if compiled else "compact")
    for row in source_rows:
        row_key = _row_key(datatable.id, {"id": row["id"]})
        result.record_materialized_entity(
            row_key=row_key,
            entity=_EntityEndpointRef(
                id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=uuid.uuid4()
            ),
            identities={"id": row["id"]},
            identity_filter={"id": row["id"]},
            contribution_id=uuid.uuid4(),
            is_new=False,
        )
    cache = Mock(releases_windows=False)

    lookup_windows = []
    processed_entities = []
    if mid_batch_drain:
        saved_refs = dict(result.entity_refs)
        result.entity_refs.clear()

        def load_refs(keys):
            keys = list(keys)
            lookup_windows.append(keys)
            return {key: saved_refs[key] for key in keys}

        result.scratch = SimpleNamespace(entity_refs=load_refs, has_keys=lambda *_a: set())

        def write_and_drain(*_args, **kwargs):
            processed_entities.append(kwargs["entity"].id)
            # A persistence drain clears scratch-backed references before the
            # aggregate source batch has necessarily finished consuming them.
            result.entity_refs.clear()
            result.missing_entity_ref_keys.clear()

        monkeypatch.setattr(
            aggregate_relationships, "compile_bundled_relationship_edges", write_and_drain
        )
        monkeypatch.setattr(
            aggregate_relationships, "materialize_row_relationships", write_and_drain
        )

    if compiled:
        aggregate_relationships.compile_aggregate_relationship_rows(
            Mock(),
            rows=RowSource.from_list(source_rows),
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            projection_envelope=Mock(),
            relationship_projection_envelope=Mock(),
            resolved_relationship_mappings=[],
            result=result,
            progress_callback=None,
            write_batch_size=2,
            drain_batch=lambda _result: None,
            relationship_write_batch_size=3,
        )
    else:
        aggregate_relationships.materialize_aggregate_relationship_rows(
            Mock(),
            rows=RowSource.from_list(source_rows),
            mapping=mapping,
            datatable=datatable,
            run=run,
            validation=validation,
            tenant_id=None,
            actor_id=None,
            lineage_emitter=Mock(),
            projection_envelope=Mock(),
            relationship_projection_envelope=Mock(),
            existing=cache,
            existing_entities_by_id=cache,
            relationship_cache=cache,
            relationship_contribution_ids={},
            resolved_relationship_mappings=[],
            result=result,
            progress_callback=None,
            write_batch_size=2,
            drain_batch=lambda _result: None,
        )

    expected_batch = 3 if compiled else 2
    if mid_batch_drain:
        assert processed_entities == [
            saved_refs[_row_key(datatable.id, {"id": row["id"]})].entity.id for row in source_rows
        ]
        assert [len(keys) for keys in lookup_windows] == [
            min(expected_batch, len(source_rows) - start)
            for start in range(0, len(source_rows), expected_batch)
        ]
    assert scopes == [
        item
        for start in range(0, 5, expected_batch)
        for item in (
            ("enter", list(range(start, min(start + expected_batch, 5)))),
            ("release", list(range(start, min(start + expected_batch, 5)))),
        )
    ]
