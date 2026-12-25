from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation, _json_safe
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    CompiledRowPlan,
    CompiledRowPreparationError,
    PreparedCompiledRow,
    prepare_compiled_row_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.scripts.benchmarks.benchmark_tabular_row_compiler_batch import (
    _verify_against_artifact,
    run_benchmark,
)


def _validation(*, property_mappings: list[dict[str, str]]) -> MappingValidation:
    return MappingValidation(
        entity_type="game",
        identity_columns=["game_id"],
        name_column="name",
        name_template="{name} / {game_id}",
        name_template_tokens=("name", "game_id"),
        property_mappings=property_mappings,
        relationship_mappings=[],
    )


def test_batch_preparation_reuses_native_row_and_builds_static_products() -> None:
    datatable_id = uuid.uuid4()
    row = {"game_id": 7, "name": "Final", "score": 42}
    validation = _validation(property_mappings=[{"property": "score", "column": "score"}])
    prefix = '{"datatable_id":' + f'"{datatable_id}"' + ',"identity":'

    prepared = prepare_compiled_row_batch(
        [row],
        validation=validation,
        source_column_names=["game_id", "name", "score"],
        row_key_prefix=prefix,
        native_source_rows=True,
        name_template_parts=("", "name", " / ", "game_id", ""),
        plan=CompiledRowPlan.for_validation(validation),
    )

    item = prepared[0]
    assert isinstance(item, PreparedCompiledRow)
    assert item.row is row
    assert item.source_row is row
    assert item.identities == {"game_id": 7}
    assert item.row_key == _row_key(datatable_id, item.identities)
    assert item.canonical_name == "Final / 7"
    assert item.properties == {"score": 42}


def test_batch_preparation_fallback_copies_nested_source_values() -> None:
    datatable_id = uuid.uuid4()
    row = {
        "game_id": "g-1",
        "name": "Archive",
        "when": datetime(2026, 9, 3, 12, 0),
        "payload": '{"source": "archive"}',
    }
    validation = _validation(
        property_mappings=[{"property": "payload", "column": "payload", "type": "json"}]
    )
    prefix = '{"datatable_id":' + f'"{datatable_id}"' + ',"identity":'

    prepared = prepare_compiled_row_batch(
        [row],
        validation=validation,
        source_column_names=["game_id", "name", "when", "payload"],
        row_key_prefix=prefix,
        native_source_rows=False,
        name_template_parts=("", "name", " / ", "game_id", ""),
    )

    item = prepared[0]
    assert isinstance(item, PreparedCompiledRow)
    assert item.source_row is not row
    assert item.source_row["when"] == _json_safe(row["when"])
    assert item.properties == {"payload": {"source": "archive"}}


@pytest.mark.parametrize("source_value", [None, ""])
def test_prepared_rows_keep_explicit_null_for_each_mapped_source_column(source_value) -> None:
    validation = _validation(property_mappings=[{"property": "score", "column": "score"}])
    prepared = prepare_compiled_row_batch(
        [{"game_id": 7, "name": "Final", "score": source_value}],
        validation=validation,
        source_column_names=["game_id", "name", "score"],
        row_key_prefix='{"datatable_id":"' + str(uuid.uuid4()) + '","identity":',
        native_source_rows=True,
    )
    assert isinstance(prepared[0], PreparedCompiledRow)
    assert prepared[0].properties == {"score": None}


def test_batch_preparation_keeps_identity_for_row_data_failure() -> None:
    datatable_id = uuid.uuid4()
    row = {"game_id": "g-1", "name": "Broken", "payload": "not-json"}
    validation = _validation(
        property_mappings=[{"property": "payload", "column": "payload", "type": "json"}]
    )
    prefix = '{"datatable_id":' + f'"{datatable_id}"' + ',"identity":'

    prepared = prepare_compiled_row_batch(
        [row],
        validation=validation,
        source_column_names=["game_id", "name", "payload"],
        row_key_prefix=prefix,
        native_source_rows=True,
    )

    item = prepared[0]
    assert isinstance(item, CompiledRowPreparationError)
    assert item.row_key == _row_key(datatable_id, {"game_id": "g-1"})
    assert "invalid JSON" in str(item.error)


def test_batch_preparation_does_not_hide_unexpected_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.ontology.tabular_mapping.materialization.compiled_rows as module

    monkeypatch.setattr(module, "_render_canonical_name", SimpleNamespace())
    validation = _validation(property_mappings=[])
    with pytest.raises(TypeError):
        prepare_compiled_row_batch(
            [{"game_id": "g-1", "name": "Game"}],
            validation=validation,
            source_column_names=["game_id", "name"],
            row_key_prefix='{"datatable_id":"id","identity":',
            native_source_rows=True,
        )


def test_production_shape_batch_artifact_keeps_semantic_parity() -> None:
    artifact_path = Path(__file__).parents[2] / "fixtures" / "tabular_row_compiler_batch.json"
    result = run_benchmark(rows=2_000, batch_size=500, iterations=1)
    _verify_against_artifact(result, json.loads(artifact_path.read_text()))
