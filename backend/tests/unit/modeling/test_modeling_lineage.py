"""Model lifecycle lineage preserves immutable input/output transactions."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.assets import AssetKind
from backend.modules.modeling import run_lineage


def _run() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        model_id=uuid.uuid4(),
        requested_by=uuid.uuid4(),
        source_model_version_id=uuid.uuid4(),
        output_model_version_id=None,
        input_manifest_sha256="a" * 64,
        result_manifest_sha256="b" * 64,
        input_bindings=[],
    )


@pytest.mark.parametrize("role", ["prediction", "evaluation"])
def test_prediction_lineage_records_model_and_exact_input_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    run = _run()
    input_table_id = uuid.uuid4()
    input_transaction_id = uuid.uuid4()
    output_table_id = uuid.uuid4()
    output_transaction_id = uuid.uuid4()
    run.input_bindings = [
        {
            "role": role,
            "table_id": str(input_table_id),
            "transaction_id": str(input_transaction_id),
        }
    ]
    edges: list[dict[str, object]] = []
    monkeypatch.setattr(
        run_lineage,
        "record_edge",
        lambda _session, **kwargs: edges.append(kwargs),
    )

    run_lineage.record_prediction_lineage(
        SimpleNamespace(),
        run,
        output_datatable_id=output_table_id,
        output_transaction_id=output_transaction_id,
    )

    assert len(edges) == 2
    assert edges[0]["upstream_kind"] == AssetKind.MODEL
    assert edges[0]["downstream_id"] == output_table_id
    assert edges[0]["edge_type"] == "produces"
    assert edges[1]["upstream_id"] == input_table_id
    assert edges[1]["locator"] == {"transaction_id": str(input_transaction_id)}
    assert edges[1]["downstream_locator"] == {"transaction_id": str(output_transaction_id)}


def test_training_lineage_is_version_distinct_through_transaction_locator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run()
    table_id = uuid.uuid4()
    transaction_id = uuid.uuid4()
    run.output_model_version_id = uuid.uuid4()
    run.input_bindings = [
        {
            "role": "train",
            "table_id": str(table_id),
            "transaction_id": str(transaction_id),
        }
    ]
    edges: list[dict[str, object]] = []
    monkeypatch.setattr(
        run_lineage,
        "record_edge",
        lambda _session, **kwargs: edges.append(kwargs),
    )

    run_lineage.record_training_lineage(SimpleNamespace(), run)

    assert edges[0]["upstream_id"] == table_id
    assert edges[0]["downstream_kind"] == AssetKind.MODEL
    assert edges[0]["locator"] == {"transaction_id": str(transaction_id)}
    assert edges[0]["edge_metadata"]["model_version_id"] == str(run.output_model_version_id)
