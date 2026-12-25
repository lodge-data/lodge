"""Every manual entity write uses the shared declared-property boundary."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize(
    "path,required",
    [
        (
            "backend/api/ontology/manual_writes.py",
            {"prepare_property_write", "write_schemas_by_type", "write_dated_values"},
        ),
        (
            "backend/api/ontology/entity_profile_writes.py",
            {"prepare_property_write", "write_schemas_by_type", "write_dated_values"},
        ),
        (
            "backend/core/agent/materialize_tool.py",
            {"prepare_property_write", "write_schemas_by_type", "write_dated_values"},
        ),
        ("backend/api/ontology/entity_profile_bulk_writes.py", {"apply_entity_profile_update"}),
    ],
)
def test_entity_writers_use_the_shared_property_boundary(path, required):
    tree = ast.parse((ROOT / path).read_text())
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert required <= calls


def test_dated_values_use_governed_observations():
    tree = ast.parse((ROOT / "backend/modules/ontology/property_writes/write_plan.py").read_text())
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert {
        "insert_entity_timeseries_observation",
        "apply_native_shadows",
        "place_entities_from_history",
    } <= calls
