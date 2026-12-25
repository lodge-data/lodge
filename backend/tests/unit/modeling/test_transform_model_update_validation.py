"""TransformUpdate validation tests."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from backend.models.transforms import (
    MAX_OPERATION_CONFIG_BYTES,
    MAX_SOURCE_CODE_BYTES,
    TransformUpdate,
)

pytestmark = pytest.mark.unit


class TestUpdateValidation:
    def test_update_partial_passes(self) -> None:
        payload = TransformUpdate(display_name="renamed")
        assert payload.display_name == "renamed"
        assert payload.source_code is None

    def test_update_oversize_source_rejected(self) -> None:
        with pytest.raises(ValidationError, match="exceeds"):
            TransformUpdate(source_code="a" * (MAX_SOURCE_CODE_BYTES + 1))

    def test_update_empty_display_name_rejected(self) -> None:
        # Optional field, but if present must be non-empty.
        with pytest.raises(ValidationError):
            TransformUpdate(display_name="   ")

    def test_update_invalid_inputs_rejected(self) -> None:
        with pytest.raises(ValidationError, match="must carry an 'id' key"):
            TransformUpdate(inputs=[{"kind": "datatable"}])  # no id

    def test_update_query_inputs_do_not_require_static_asset_id(self) -> None:
        payload = TransformUpdate(
            inputs=[
                {
                    "kind": "document",
                    "mode": "query",
                    "name": "documents",
                    "where": {"connector_id": str(uuid.uuid4())},
                }
            ]
        )

        assert payload.inputs is not None
        assert payload.inputs[0]["kind"] == "document"

    def test_update_operation_config_cap_enforced(self) -> None:
        with pytest.raises(ValidationError, match="operation_config exceeds"):
            TransformUpdate(operation_config={"payload": "a" * (MAX_OPERATION_CONFIG_BYTES + 1)})
