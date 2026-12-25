"""Computed values are sent exactly as the read built them, to members and to visitors."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.api.ontology.computed_value_schemas import EntityComputedValues
from backend.tests.support.wire_shape import assert_wire_unchanged

pytestmark = pytest.mark.unit

OPERATION = {
    "kind": "operation_run",
    "operation_type_id": str(uuid.uuid4()),
    "operation_type_name": "evaluate",
    "operation_type_label": "Evaluate",
    "target_entity_id": str(uuid.uuid4()),
}
CHANGE = {
    "entity_id": str(uuid.uuid4()),
    "entity_name": None,
    "entity_type": "part",
    "change": "properties_changed",
    "properties": ["value"],
    "restricted_property_count": 1,
    "changed_at": "2026-07-01T10:00:00+00:00",
}


@pytest.mark.parametrize(
    "rerun",
    [
        OPERATION,
        {**OPERATION, "parameters": {}},
        {**OPERATION, "parameters": {"depth": 2, "ratio": 1.0, "note": None}},
        {"kind": "pipeline_run", "definition_id": str(uuid.uuid4()), "node_key": "write"},
        None,
    ],
    ids=["parameters_withheld", "no_parameters", "parameters", "pipeline", "gone"],
)
def test_the_body_is_served_unchanged(rerun: dict[str, Any] | None) -> None:
    value = {
        "property_name": "score",
        "computed_at": "2026-07-01T09:00:00.5+00:00",
        "producer": {
            "kind": "operation_run",
            "run_id": str(uuid.uuid4()),
            "node_key": None,
            "source_kind": "ontology_operation",
            "source_id": str(uuid.uuid4()),
        },
        "inputs_recorded": True,
        "input_count": 1,
        "stale": True,
        "changed_inputs": [CHANGE],
        "rerun": rerun,
    }
    assert_wire_unchanged(
        EntityComputedValues,
        {"entity_id": str(uuid.uuid4()), "values": [value], "stale_count": 1},
    )
