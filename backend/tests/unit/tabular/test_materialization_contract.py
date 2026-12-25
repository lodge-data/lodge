"""Unit tests for the canonical materialization event payload."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.asset_locators import LocatorValidationError
from backend.modules.assets.types import AssetKind
from backend.modules.lineage.materialization_contract import (
    MATERIALIZATION_EVENT_SCHEMA,
    build_materialization_event_payload,
    normalize_materialization_context,
)

pytestmark = pytest.mark.unit


def test_build_materialization_event_payload_preserves_base_and_overwrites_contract() -> None:
    target_id = uuid.uuid4()
    payload = build_materialization_event_payload(
        base={
            "row_count": 3,
            "producer_kind": "spoofed",
            "target_asset_kind": "spoofed",
        },
        producer_kind="transform",
        producer_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        materialization_role="transform_output",
        target_asset_kind=AssetKind.DATATABLE,
        target_asset_id=target_id,
        target_mode="create_asset",
        output_locator={"cell": {"row_key": "r1", "column": "name"}},
        downstream_policy="pipeline_deferred",
    )

    assert payload["materialization_event_schema"] == MATERIALIZATION_EVENT_SCHEMA
    assert payload["row_count"] == 3
    assert payload["producer_kind"] == "transform"
    assert payload["producer_id"] == "00000000-0000-0000-0000-000000000001"
    assert payload["target_asset_kind"] == "datatable"
    assert payload["target_asset_id"] == str(target_id)
    assert payload["target_mode"] == "create_asset"
    assert payload["output_locator"] == {"cell": {"row_key": "r1", "column": "name"}}
    assert payload["downstream_policy"] == "pipeline_deferred"


def test_normalize_materialization_context_keeps_known_bounded_fields() -> None:
    run_id = uuid.uuid4()
    assert normalize_materialization_context(
        {
            "producer_kind": "managed_pipeline",
            "producer_id": run_id,
            "managed_pipeline_run_id": run_id,
            "ignored": "nope",
            "trigger_actor_id": None,
        }
    ) == {
        "managed_pipeline_run_id": str(run_id),
        "producer_id": str(run_id),
        "producer_kind": "managed_pipeline",
    }


def test_build_materialization_event_payload_rejects_invalid_output_locator() -> None:
    with pytest.raises(LocatorValidationError):
        build_materialization_event_payload(
            producer_kind="transform",
            materialization_role="transform_output",
            target_asset_kind=AssetKind.DATATABLE,
            target_asset_id=uuid.uuid4(),
            output_locator={"definitely_not_a_datatable_locator": "bad"},
        )
