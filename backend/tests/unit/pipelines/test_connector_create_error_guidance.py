"""A rejected connector payload must say what the type actually accepts.

The agent once guessed HTTP connector
fields (base_url, path, query_params), the schema rejected them, and the
agent reported "http is not an exposed registered connector type" and
declared a platform blocker. The type WAS registered and exposed; only the
payload was wrong. A rejection that does not name the type and its accepted
fields is indistinguishable from a missing capability.
"""

from __future__ import annotations

import pytest

from backend.core.agent.workflow_automation.connector_controls import (
    schema_shape_hint,
)

pytestmark = pytest.mark.unit

_HTTP_CONFIG_SCHEMA = {
    "type": "object",
    "required": ["dataset_url", "data_format", "output_table_name", "primary_key"],
    "properties": {
        "dataset_url": {"type": "string"},
        "data_format": {"type": "string"},
        "output_table_name": {"type": "string"},
        "primary_key": {"type": "array", "items": {"type": "string"}},
        "records_path": {"type": "string"},
    },
}


def test_shape_hint_lists_required_then_optional_fields() -> None:
    hint = schema_shape_hint(_HTTP_CONFIG_SCHEMA)

    assert "required: dataset_url, data_format, output_table_name, primary_key" in hint
    assert "optional: records_path" in hint


def test_shape_hint_handles_schema_with_no_properties() -> None:
    assert schema_shape_hint({"type": "object"}) == "this connector accepts no fields here"


def test_unknown_keys_rejection_names_type_and_accepted_fields() -> None:
    from backend.core.agent.workflow_automation.connector_controls import (
        _validate_for_type,
    )

    with pytest.raises(ValueError) as excinfo:
        _validate_for_type(
            "http_dataset",
            # A shape an agent tends to invent.
            {"base_url": "https://kenpom.com", "path": "/api", "auth": "bearer"},
            _HTTP_CONFIG_SCHEMA,
            field_name="config",
            partial=True,
        )

    message = str(excinfo.value)
    # Names the type as registered, so "not exposed" is not a plausible reading.
    assert "http_dataset" in message
    assert "is registered" in message
    # Names the offending keys and the accepted shape, so the caller can retry.
    assert "base_url" in message
    assert "dataset_url" in message


def test_missing_required_field_rejection_also_carries_the_shape() -> None:
    from backend.core.agent.workflow_automation.connector_controls import (
        _validate_for_type,
    )

    with pytest.raises(ValueError) as excinfo:
        _validate_for_type(
            "http_dataset",
            {"dataset_url": "https://kenpom.com/api"},
            _HTTP_CONFIG_SCHEMA,
            field_name="config",
            partial=False,
        )

    message = str(excinfo.value)
    assert "http_dataset" in message
    assert "data_format" in message


def test_contract_tells_the_agent_to_use_the_published_schema() -> None:
    from backend.core.agent.workflow_automation.contract import (
        automation_builder_contract,
    )

    planning = " ".join(automation_builder_contract()["planning_order"])

    # Points at the real HTTP type and its actual required fields...
    assert "http_dataset" in planning
    assert "dataset_url" in planning
    assert "api_key credential" in planning
    # ...and forbids the two known failure modes.
    assert "never report a registered" in planning.casefold()
    assert "tokens into function source code" in planning.casefold()
