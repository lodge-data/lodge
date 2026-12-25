"""Copy authored configuration while resetting credentials, outputs and execution."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.modules.assets import AssetKind

# Explicit authored fields keep new runtime/credential columns out of copies by
# default. Every reset below is a product behavior, not a generic ORM clone.
FIELDS: dict[AssetKind, tuple[str, ...]] = {
    AssetKind.APP_WORKSPACE: (
        "name",
        "description",
        "source_files",
        "source_directories",
        "dependencies",
    ),
    AssetKind.TRANSFORM: (
        "display_name",
        "description",
        "kind",
        "operation_kind",
        "operation_config",
        "source_code",
        "inputs",
    ),
    AssetKind.MODEL: (
        "name",
        "description",
        "task_type",
        "target_column",
        "entity_key_column",
        "event_time_column",
        "input_schema",
        "output_schema",
        "training_spec",
        "release_policy",
    ),
    AssetKind.WEB_CORPUS: ("name", "description", "default_crawl_config"),
    AssetKind.NETWORK_MAPPING: (
        "display_name",
        "node_table_id",
        "edge_table_id",
        "node_id_col",
        "node_label_col",
        "edge_source_col",
        "edge_target_col",
        "edge_weight_col",
        "color_by_col",
        "size_by_col",
        "shape_by_col",
        "filters",
    ),
    AssetKind.NETWORK_WORKSPACE: (
        "name",
        "description",
        "source_type",
        "mapping_id",
        "settings_json",
    ),
    AssetKind.CONNECTOR: ("connector_type", "display_name"),
    AssetKind.WORKFLOW_AUTOMATION: (
        "name",
        "description",
        "workspace_kind",
        "retry_policy",
        "freshness_policy",
        "test_scenarios",
    ),
}


def safe_connector_config(value: Any, schema: dict[str, Any]) -> Any:
    """Only schema-declared non-secret configuration crosses to a new connector."""
    if schema.get("x-lodge-secret") or schema.get("format") == "password":
        return None
    if isinstance(value, dict):
        declared = schema.get("properties", {})
        return {
            key: safe_connector_config(item, declared[key])
            for key, item in value.items()
            if key in declared
            and not declared[key].get("x-lodge-secret")
            and declared[key].get("format") != "password"
        }
    if isinstance(value, list):
        return [safe_connector_config(item, schema.get("items", {})) for item in value]
    return deepcopy(value)


def configuration(kind: AssetKind, source: Any) -> dict[str, Any]:
    values = {field: deepcopy(getattr(source, field)) for field in FIELDS[kind]}
    if kind == AssetKind.CONNECTOR:
        from backend.core.connectors.sources import SourceRegistry

        spec = SourceRegistry.get(source.connector_type).spec()
        values.update(
            config_json=safe_connector_config(source.config_json, spec.config_schema),
            credentials_encrypted="",
            account_id=None,
            status="disconnected",
        )
    elif kind == AssetKind.WORKFLOW_AUTOMATION:
        values.update(triggers_enabled=False, active_version=1)
    elif kind == AssetKind.TRANSFORM:
        values.update(
            version=1,
            output_asset_kind=None,
            output_asset_id=None,
            schedule_cron=None,
            auto_rerun_on_upstream=False,
            published_version_id=None,
            published_at=None,
            published_by=None,
        )
    elif kind == AssetKind.MODEL:
        values.update(config_version=1, source_sha256=None, source_revision=0)
    elif kind == AssetKind.WEB_CORPUS:
        values["status"] = "draft"
    return values
