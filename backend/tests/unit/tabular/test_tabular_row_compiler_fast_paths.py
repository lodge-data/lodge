from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import SQLAlchemyError

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
    _json_safe,
    _json_safe_source_row,
    _native_source_row_types,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    TabularIdentifierClaimSpec,
    add_source_defined_identifier_claims_for_row,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
    _row_key_with_datatable_prefix,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value,
)
from backend.modules.ontology.tabular_mapping.materialization.rows import (
    materialize_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    parse_valid_time_cell,
    relationship_valid_interval,
)
from backend.modules.ontology.tabular_mapping.validation.fields import (
    _render_canonical_name,
)
from backend.scripts.benchmarks.benchmark_tabular_row_compiler_ab import run_benchmark


def test_native_source_rows_are_reused_and_non_native_values_keep_normalization() -> None:
    native = {"id": 7, "name": "Acme", "score": 0.5}
    assert _json_safe_source_row(native, ["id", "name", "score"]) is native

    dated = {"id": 7, "when": datetime(2026, 9, 3, 12, 0), "day": date(2026, 9, 3)}
    normalized = _json_safe_source_row(dated, ["id", "when", "day"])
    assert normalized == {column: _json_safe(dated[column]) for column in dated}
    assert normalized is not dated


def test_schema_native_fast_path_excludes_temporal_and_nested_columns() -> None:
    class Table:
        columns = [{"type": "BIGINT"}, {"type": "TEXT"}]

    assert _native_source_row_types(Table())
    Table.columns = [{"type": "BIGINT"}, {"type": "TIMESTAMP"}]
    assert not _native_source_row_types(Table())


def test_prefixed_row_key_is_byte_for_byte_identical() -> None:
    datatable_id = uuid.uuid4()
    identity = {"account_id": 17, "region": "us-east"}
    prefix = (
        '{"datatable_id":' + json.dumps(str(datatable_id), separators=(",", ":")) + ',"identity":'
    )
    assert _row_key_with_datatable_prefix(prefix, identity) == _row_key(datatable_id, identity)


def test_compiled_name_parts_match_the_legacy_renderer() -> None:
    row = {"first": "Ada", "last": "Lovelace"}
    identities = {"id": 1}
    assert _render_canonical_name(
        row=row,
        identities=identities,
        name_template="{first} / {last}",
        name_column=None,
    ) == _render_canonical_name(
        row=row,
        identities=identities,
        name_template="{first} / {last}",
        name_column=None,
        name_template_tokens=("first", "last"),
        name_template_parts=("", "first", " / ", "last", ""),
    )


def test_compiled_loop_reuses_prefetched_identity_and_row_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    import backend.modules.ontology.tabular_mapping.materialization.rows as rows_module

    monkeypatch.setattr(
        rows_module.identifier_targets,
        "prepare",
        lambda *_a, **_k: ([], {}, SimpleNamespace(enabled=False, resolve=lambda *_a, **_k: {})),
    )
    monkeypatch.setattr(
        rows_module,
        "generated_entity_projection_column_values",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(rows_module, "can_compile_new_bundled_rows", lambda **_kwargs: True)
    monkeypatch.setattr(
        rows_module,
        "compile_new_bundled_row",
        lambda **kwargs: captured.update(kwargs),
    )

    _run_compiled_row_loop()

    assert captured["precomputed_identity"] == {"id": 1}
    assert isinstance(captured["precomputed_row_key"], str)


def test_identifier_claims_accept_compiled_contribution_values() -> None:
    entity_id = uuid.uuid4()
    contribution_id = uuid.uuid4()
    project_id = uuid.uuid4()
    source_asset_id = uuid.uuid4()
    namespace_id = uuid.uuid4()
    contribution = {
        "id": contribution_id,
        "mapping_id": uuid.uuid4(),
        "row_key": "game-4",
        "identity_values": {"email": "ada@example.com"},
        "source_transaction_id": None,
    }
    projection_envelope = SimpleNamespace(
        project_id=project_id,
        tenant_id=None,
        project_branch_id=None,
        run_id=uuid.uuid4(),
        source=SimpleNamespace(
            asset_kind=SimpleNamespace(value="datatable"),
            asset_id=source_asset_id,
            materialization_id=None,
        ),
    )
    pending: list[dict[str, object]] = []

    assert (
        add_source_defined_identifier_claims_for_row(
            SimpleNamespace(),
            specs=[TabularIdentifierClaimSpec("email", "email", 1.0)],
            namespaces={"email": SimpleNamespace(id=namespace_id)},
            row={"email": "ada@example.com"},
            entity=SimpleNamespace(id=entity_id, entity_type="person"),
            contribution=contribution,
            projection_envelope=projection_envelope,
            pending_values=pending,
        )
        == 1
    )
    assert pending[0]["entity_tabular_contribution_id"] == contribution_id


def test_relationship_fanout_reuses_the_json_safe_source_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import (
        compiled_relationship_bundles,
    )
    from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

    source_row = {"target": "abc"}
    seen_rows: list[dict[str, object]] = []
    target = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=None)
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=target.project_id)
    resolved = SimpleNamespace(
        relationship={
            "source_columns": ["target"],
            "target_identity_columns": ["target"],
            "relationship_type": "plays_for",
            "valid_from_column": "since",
        },
        direct_target_entities_by_identity={("abc",): target},
        target_identity_types={},
    )
    monkeypatch.setattr(
        compiled_relationship_bundles,
        "relationship_edge_interval",
        lambda _rel, _validation, row, **_kwargs: (seen_rows.append(row), (None, None))[1],
    )
    monkeypatch.setattr(
        compiled_relationship_bundles,
        "compile_new_relationship_bundle_observation",
        lambda **_kwargs: None,
    )

    compiled_relationship_bundles.compile_bundled_relationship_edges(
        row={"target": "abc"},
        source_row=source_row,
        row_key="row-key",
        row_index=0,
        entity=SimpleNamespace(id=uuid.uuid4(), project_id=mapping.project_id, tenant_id=None),
        mapping=mapping,
        validation=MappingValidation(
            entity_type="game",
            identity_columns=["target"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[resolved.relationship],
        ),
        projection_envelope=SimpleNamespace(tenant_id=None, run_id=uuid.uuid4()),
        relationship_projection_envelope=SimpleNamespace(tenant_id=None, project_branch_id=None),
        resolved_relationship_mappings=[resolved],
        result=MaterializedRows(),
    )

    assert seen_rows == [source_row]


def test_aggregate_relationship_compiler_uses_native_source_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import (
        aggregate_relationships,
    )

    source_row = {"id": 1, "target": "abc"}
    captured: list[dict[str, object]] = []
    identity_calls = 0
    row_key_calls = 0
    entity = SimpleNamespace(id=uuid.uuid4())
    ref = SimpleNamespace(entity=entity)
    result = SimpleNamespace(
        prefetch_entity_refs=lambda _keys: None,
        prefetch_unmaterialized_rows=lambda _keys: None,
        entity_ref=lambda _key: ref,
        first_unmaterialized_row=lambda _key: True,
        row_count=0,
    )
    monkeypatch.setattr(
        aggregate_relationships,
        "_ontology_source_column_names",
        lambda _table: ["id", "target"],
    )

    def identity_values(*_args, **_kwargs):
        nonlocal identity_calls
        identity_calls += 1
        return {"id": 1}

    def row_key(*_args, **_kwargs):
        nonlocal row_key_calls
        row_key_calls += 1
        return "row-key"

    monkeypatch.setattr(aggregate_relationships, "_identity_values", identity_values)
    monkeypatch.setattr(aggregate_relationships, "_row_key", row_key)
    monkeypatch.setattr(
        aggregate_relationships,
        "_json_safe_source_row",
        lambda row, _columns: (captured.append(row), source_row)[1],
    )
    monkeypatch.setattr(
        aggregate_relationships,
        "compile_bundled_relationship_edges",
        lambda **kwargs: captured.append(kwargs["source_row"]),
    )

    aggregate_relationships.compile_aggregate_relationship_rows(
        SimpleNamespace(),
        rows=RowSource.from_list([source_row]),
        mapping=SimpleNamespace(project_id=uuid.uuid4()),
        datatable=SimpleNamespace(id=uuid.uuid4()),
        validation=MappingValidation(
            entity_type="game",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
        ),
        projection_envelope=SimpleNamespace(),
        relationship_projection_envelope=SimpleNamespace(),
        resolved_relationship_mappings=[],
        result=result,
        progress_callback=None,
        write_batch_size=None,
        drain_batch=None,
    )

    assert captured == [source_row, source_row]
    assert identity_calls == 1
    assert row_key_calls == 1


def test_row_failure_boundary_samples_only_recoverable_data_errors() -> None:
    assert issubclass(RowDataError, MappingValidationError)
    assert not issubclass(RelationshipTargetResolutionError, RowDataError)


@pytest.mark.parametrize(
    "error",
    [
        MappingValidationError("invalid mapping"),
        KeyError("column"),
        TypeError("wrong value"),
        RuntimeError("programmer error"),
        SQLAlchemyError("database unavailable"),
        RelationshipTargetResolutionError("target unavailable"),
    ],
)
def test_non_row_errors_propagate_from_materialization_loop(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    _patch_compiled_row_loop(monkeypatch, error)
    with pytest.raises(type(error), match=str(error)):
        _run_compiled_row_loop()


def test_row_data_error_is_sampled_by_materialization_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_compiled_row_loop(monkeypatch, RowDataError("bad source row"))
    result = _run_compiled_row_loop()
    assert result.failure_count == 1
    assert result.failures == [{"row_index": 0, "error": "bad source row"}]


def _patch_compiled_row_loop(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    import backend.modules.ontology.tabular_mapping.materialization.rows as rows_module

    monkeypatch.setattr(
        rows_module.identifier_targets,
        "prepare",
        lambda *_a, **_k: ([], {}, SimpleNamespace(enabled=False, resolve=lambda *_a, **_k: {})),
    )
    monkeypatch.setattr(
        rows_module,
        "generated_entity_projection_column_values",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(rows_module, "can_compile_new_bundled_rows", lambda **_kwargs: True)
    monkeypatch.setattr(
        rows_module,
        "compile_new_bundled_row",
        lambda **_kwargs: (_ for _ in ()).throw(error),
    )


def _run_compiled_row_loop():
    validation = MappingValidation(
        entity_type="person",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
    )
    result = materialize_rows(
        SimpleNamespace(),
        rows=RowSource.from_list([{"id": 1}]),
        mapping=SimpleNamespace(id=uuid.uuid4(), mapping_config={}),
        datatable=SimpleNamespace(
            id=uuid.uuid4(),
            columns=[{"name": "id", "type": "BIGINT"}],
            live_transaction_id=None,
        ),
        run=SimpleNamespace(id=uuid.uuid4()),
        validation=validation,
        tenant_id=None,
        actor_id=None,
        relationship_projection_enabled=False,
        lineage_emitter=None,
        projection_envelope=SimpleNamespace(project_branch_id=uuid.uuid4()),
        relationship_projection_envelope=SimpleNamespace(),
        existing=SimpleNamespace(prefetch=lambda _keys, **_options: None),
        existing_entities_by_id=SimpleNamespace(),
        relationship_cache=SimpleNamespace(),
        relationship_contribution_ids={},
        resolved_relationship_mappings=[],
    )
    return result


def test_invalid_json_is_a_recoverable_row_data_error() -> None:
    with pytest.raises(RowDataError, match="planned_route.*invalid JSON"):
        mapped_property_value(
            "not-json",
            {"property": "planned_route", "type": "json"},
        )


def test_blank_identity_is_a_row_data_error() -> None:
    with pytest.raises(RowDataError, match="identity columns contain blank values"):
        _identity_values({"id": ""}, ["id"])


def test_malformed_and_reversed_valid_time_are_row_data_errors() -> None:
    with pytest.raises(RowDataError, match="not an ISO date"):
        parse_valid_time_cell("not-a-date", edge="from", label="relationship.valid_from")
    with pytest.raises(RowDataError, match="is after"):
        relationship_valid_interval(
            {"valid_from_column": "start", "valid_to_column": "end"},
            {"start": "2025", "end": "2024"},
            idx_label="relationship[0]",
        )


def test_checked_in_ab_contract_holds_for_a_small_run() -> None:
    result = run_benchmark(rows=1_000, iterations=2)
    assert result["cases"]["native"]["checksum_equal"]
    assert result["cases"]["native"]["fast_aliases_source_rows"]
    assert not result["cases"]["fallback"]["fast_aliases_source_rows"]
    assert result["cases"]["native"]["fast_to_legacy_ratio"] < 0.75
    assert result["cases"]["fallback"]["fast_to_legacy_ratio"] < 1.75
