"""Tests for the transform operation-kind registry."""

from __future__ import annotations

import pytest

from backend.modules.transforms.operation_registry import (
    OPERATION_KIND_CODE,
    TransformOperationValidationError,
    list_operation_specs,
    normalize_operation_config_shape,
)

pytestmark = pytest.mark.unit


def test_operation_specs_contain_only_code() -> None:
    specs = {spec.kind: spec for spec in list_operation_specs()}
    assert set(specs) == {OPERATION_KIND_CODE}
    assert specs[OPERATION_KIND_CODE].managed_execution is False
    assert specs[OPERATION_KIND_CODE].allowed_transform_kinds == ("sql", "python")


@pytest.mark.parametrize("transform_kind", ["sql", "python"])
def test_code_config_passes_through_for_raw_kinds(transform_kind: str) -> None:
    config = normalize_operation_config_shape(
        transform_kind=transform_kind,
        operation_kind=OPERATION_KIND_CODE,
        operation_config={"free_form": True},
    )
    assert config == {"free_form": True}


def test_unknown_operation_kind_rejected() -> None:
    for legacy_kind in ("geocoding", "web_enrichment", "ai_agent", "network_mapping"):
        with pytest.raises(TransformOperationValidationError, match="operation_kind must be one"):
            normalize_operation_config_shape(
                transform_kind="sql",
                operation_kind=legacy_kind,
                operation_config={},
            )


def test_managed_transform_kind_rejected_for_code() -> None:
    with pytest.raises(TransformOperationValidationError, match="not valid for transform.kind"):
        normalize_operation_config_shape(
            transform_kind="managed",
            operation_kind=OPERATION_KIND_CODE,
            operation_config={},
        )
