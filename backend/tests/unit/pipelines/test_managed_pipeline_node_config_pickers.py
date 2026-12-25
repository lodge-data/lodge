"""Every operator-facing node setting has a control the step inspector can render.

The inspector hides a reference id or an object setting unless the node schema
names a guided picker for it, so a setting without one cannot be edited in the
product. These checks keep new node settings from shipping as raw ids or JSON.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.managed_pipelines.model_parameters import RUN_NODE_PARAMETER
from backend.modules.managed_pipelines.nodes.base import (
    BASE_NODE_DEFINITIONS,
    base_definition_for_node_type,
)

# Mirrors the `x-lodge-picker` union in frontend/src/api/types.ts.
KNOWN_PICKERS = frozenset(
    {
        "entity_type",
        "entity_types",
        "property_filters",
        "linked_to",
        "video",
        "object_state",
        "operation_type",
        "function",
        "agent_task",
        "writable_connection",
        "notification_connection",
        "model",
        "model_version",
        "approved_model_version",
        "compute_profile",
        "version_compute_profile",
        "datatable",
        "datatables",
        "mapping_template",
        "upstream_node",
        "named_values",
        "quality_rule",
        "webhook_subscription",
        "alert_channel",
    }
)

# Set and read by the runtime or by a node's own inspector, never edited as a field.
# Mirrors INTERNAL_CONFIG_KEYS in the frontend inspectorConfigFields.ts.
INTERNAL_KEYS = frozenset(
    {
        "upstream_node_key",
        "configuration_required",
        "missing_config",
        "static_input_assets",
        "prompt_overrides",
        "published_only",
        "settings",
    }
)

PLAIN_TYPES = frozenset({"string", "number", "integer", "boolean"})


def _definitions():
    return list(BASE_NODE_DEFINITIONS)


def _needs_picker(key: str, field: dict[str, Any]) -> bool:
    if field.get("type") == "object":
        children = field.get("properties") or {}
        plain_group = bool(children) and all(
            child.get("type") in PLAIN_TYPES
            and not name.endswith("_id")
            and child.get("format") != "uuid"
            for name, child in children.items()
        )
        return not plain_group
    return key.endswith("_id") or field.get("format") == "uuid"


@pytest.mark.parametrize("definition", _definitions(), ids=lambda d: d.key)
def test_reference_and_object_settings_name_a_picker(definition) -> None:
    properties = (definition.draft_config_schema or {}).get("properties", {})
    missing = [
        key
        for key, field in properties.items()
        if key not in INTERNAL_KEYS
        and _needs_picker(key, field)
        and not field.get("x-lodge-picker")
    ]
    assert missing == [], f"{definition.key} settings without a picker: {missing}"


@pytest.mark.parametrize("definition", _definitions(), ids=lambda d: d.key)
def test_pickers_are_ones_the_inspector_renders(definition) -> None:
    properties = (definition.draft_config_schema or {}).get("properties", {})
    unknown = {
        key: field["x-lodge-picker"]
        for key, field in properties.items()
        if "x-lodge-picker" in field and field["x-lodge-picker"] not in KNOWN_PICKERS
    }
    assert unknown == {}


def test_model_predict_declares_every_setting_it_reads() -> None:
    definition = base_definition_for_node_type(ManagedPipelineNodeType.MODEL_PREDICT.value)
    assert definition is not None
    declared = set(definition.draft_config_schema["properties"])
    accepted = set(definition.optional_config) | set(definition.executable_required_config)
    # upstream_node_key is wired by connecting steps on the canvas, and
    # identity_guard is set through the definition API (docs/capabilities/models.md).
    assert declared == accepted - {"upstream_node_key", "identity_guard"}
    assert definition.draft_config_schema["required"] == ["model_version_id"]


@pytest.mark.parametrize("key", ["model_predict", "model:train"])
def test_run_parameters_refuse_the_name_the_pipeline_sets(key) -> None:
    definition = next(item for item in BASE_NODE_DEFINITIONS if item.key == key)
    parameters = definition.draft_config_schema["properties"]["parameters"]
    assert parameters["x-lodge-picker"] == "named_values"
    assert parameters["x-lodge-reserved-names"] == [RUN_NODE_PARAMETER]
