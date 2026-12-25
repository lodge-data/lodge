"""Operation effects must not silently ignore authoring mistakes."""

import pytest

from backend.modules.ontology.operations.effect_shapes import validate_effect_shape
from backend.modules.ontology.operations.errors import OperationValidationError


@pytest.mark.parametrize(
    "schema",
    [
        {"set_properties": {"priority": "high"}},
        {"effects": [], "set_properties": {"priority": "high"}},
        {"effects": [{"kind": "update_target_properties", "property": {"priority": "high"}}]},
        {"effects": [{"kind": "create_relationship", "to_entity_id": "123"}]},
        {"effects": [{"kind": "set_properties"}]},
        {"effects": [{"kind": "update_target_properties"}]},
        {"effects": [{"kind": "upsert_related_entities", "relationship_direction": "unknown"}]},
        {
            "effects": [
                {
                    "kind": "upsert_related_entities",
                    "direction": "target_to_related",
                    "relationship_direction": "from_related",
                }
            ]
        },
        {"effects": [{"kind": "create_entity", "canonical_name": "{{parameters.name}}"}]},
        {
            "effects": [
                {"kind": "upsert_related_entities", "properties": {"note": {"parameter": "note"}}}
            ]
        },
    ],
)
def test_rejects_ignored_effect_definitions(schema) -> None:
    with pytest.raises(OperationValidationError):
        validate_effect_shape(schema)


def test_accepts_state_only_operations_and_valid_effects() -> None:
    validate_effect_shape({})
    validate_effect_shape(
        {"effects": [{"kind": "update_target_properties", "properties": {"priority": "high"}}]}
    )
