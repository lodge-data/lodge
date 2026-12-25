"""Connector preview output-kind coverage."""

from __future__ import annotations

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import Source

pytestmark = pytest.mark.unit


def test_every_registered_connector_declares_preview_output_kinds() -> None:
    for connector_type in SourceRegistry.list_types():
        source_cls = SourceRegistry.get(connector_type)
        output_kinds = source_cls.preview_output_kinds({})

        assert output_kinds, connector_type
        assert set(output_kinds) <= {"documents", "tables"}


def test_every_registered_connector_has_settings_or_preview_surface() -> None:
    """A connector cannot render as a dead card in the admin UI.

    Each registered type must expose at least one operator-facing
    surface: editable config settings or a concrete sync preview.
    Credential-only connectors are not enough because credentials are
    usually entered once and then disappear from the normal operations
    flow.
    """
    dead_connectors = []
    for connector_type in SourceRegistry.list_types():
        source_cls = SourceRegistry.get(connector_type)
        spec = source_cls.spec()
        has_settings = bool((spec.config_schema.get("properties") or {}))
        has_preview = source_cls.preview_sync is not Source.preview_sync
        if not has_settings and not has_preview:
            dead_connectors.append(connector_type)

    assert not dead_connectors, (
        "Connector(s) lack both editable config settings and a concrete sync preview: "
        f"{dead_connectors}. Add at least one config_schema field or override preview_sync."
    )


@pytest.mark.parametrize(
    ("connector_type", "config", "expected"),
    [
        ("arxiv", {}, ("documents",)),
        ("airtable", {}, ("documents",)),
        ("gmail", {}, ("documents", "tables")),
        ("icloud_contacts", {"materialize_table": True}, ("tables",)),
        ("icloud_contacts", {"materialize_table": False}, ("documents",)),
        ("notion", {}, ("documents",)),
        ("google_drive", {}, ("documents", "tables")),
        ("onedrive", {}, ("documents", "tables")),
        ("s3", {}, ("documents", "tables")),
        ("azure_blob", {}, ("documents", "tables")),
        ("openalex", {"create_tables": True}, ("tables",)),
        ("openalex", {"create_tables": False}, ("documents",)),
        ("postgres_readonly", {"materialize_tables": True}, ("documents", "tables")),
        ("postgres_readonly", {"materialize_tables": False}, ("documents",)),
        ("coingecko", {"materialize_tables": True}, ("tables",)),
        ("coingecko", {"materialize_tables": False}, ("documents",)),
        ("yahoo_finance", {"materialize_tables": True}, ("tables",)),
        ("yahoo_finance", {"materialize_tables": False}, ("documents",)),
        ("yahoo_finance_live_market_data", {"materialize_tables": True}, ("tables",)),
        ("yahoo_finance_live_market_data", {"materialize_tables": False}, ("documents",)),
        ("usgs_earthquakes", {"materialize_tables": True}, ("tables",)),
        ("usgs_earthquakes", {"materialize_tables": False}, ("documents",)),
        ("coinbase_market_data", {"materialize_tables": True}, ("tables",)),
        ("coinbase_market_data", {"materialize_tables": False}, ("documents",)),
        ("hyperliquid_market_data", {"materialize_tables": True}, ("tables",)),
        ("hyperliquid_market_data", {"materialize_tables": False}, ("documents",)),
        ("college_football_data", {"materialize_tables": True}, ("tables",)),
        ("college_football_data", {"materialize_tables": False}, ("documents",)),
        ("college_basketball_data", {"materialize_tables": True}, ("tables",)),
        ("college_basketball_data", {"materialize_tables": False}, ("documents",)),
    ],
)
def test_preview_output_kinds_follow_connector_config(
    connector_type: str,
    config: dict[str, object],
    expected: tuple[str, ...],
) -> None:
    assert SourceRegistry.get(connector_type).preview_output_kinds(config) == expected
