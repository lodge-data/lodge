"""The connector type catalog says which settings choose what a connection reads."""

from __future__ import annotations

import importlib
import pkgutil

import pytest

import backend.core.connectors.sources as sources_pkg
from backend.api.connectors.types import _with_runtime_options
from backend.core.connectors.sources import SourceRegistry


@pytest.fixture(scope="module", autouse=True)
def _every_source_registered() -> None:
    for module in pkgutil.walk_packages(sources_pkg.__path__, sources_pkg.__name__ + "."):
        importlib.import_module(module.name)


def _resolved(connector_type: str):
    source_cls = SourceRegistry.get(connector_type)
    return _with_runtime_options(source_cls.spec(), [], source_cls)


def test_catalog_carries_each_source_scope_fields() -> None:
    assert _resolved("quickbooks").scope_fields == ["entities"]
    assert _resolved("slack").scope_fields == ["workspace_id", "channel_ids"]
    assert "season" in _resolved("college_basketball_data").scope_fields
    assert "season" not in _resolved("college_football_data").scope_fields


def test_every_scope_field_is_a_setting_of_its_type() -> None:
    """A declared key its schema lacks is a typo that also blinds overlap detection."""
    unknown = {}
    for connector_type in SourceRegistry.list_types():
        source_cls = SourceRegistry.get(connector_type)
        properties = source_cls.spec().config_schema.get("properties", {})
        missing = [field for field in source_cls.SCOPE_FIELDS if field not in properties]
        if missing:
            unknown[connector_type] = missing
    assert unknown == {}
