"""Human-readable formatting helpers for asset locators."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from backend.modules.asset_locators.validation import LocatorValidationError, validate_asset_locator
from backend.modules.assets import AssetKind


def format_locator_breadcrumb(kind: AssetKind, locator: Mapping[str, Any] | None) -> str | None:
    """Render a locator as a human-readable breadcrumb."""

    try:
        value = validate_asset_locator(kind, locator)
    except LocatorValidationError:
        return _json_fallback(locator)
    if value is None:
        return None

    if kind == AssetKind.CONNECTOR:
        return _format_connector(value)
    if kind in (AssetKind.DOCUMENT, AssetKind.DOCUMENT_WORKSPACE):
        return _format_document(value)
    if kind == AssetKind.FILE:
        return _format_file(value)
    if kind in (AssetKind.VIDEO, AssetKind.VIDEO_WORKSPACE):
        return _format_video(value)
    if kind == AssetKind.DATATABLE:
        return _format_datatable(value)
    if kind == AssetKind.ENTITY:
        return _format_entity(value)
    if kind == AssetKind.RELATIONSHIP:
        return _format_relationship(value)
    if kind == AssetKind.TABULAR_ONTOLOGY_MAPPING:
        return _format_tabular_ontology_mapping(value)
    if kind == AssetKind.NETWORK_GRAPH_PROJECTION:
        return _format_network_graph_projection(value)
    if kind == AssetKind.NETWORK_MAPPING:
        return _format_network_mapping(value)
    if kind == AssetKind.NETWORK_WORKSPACE:
        return _format_network(value)
    if kind == AssetKind.SPREADSHEET_WORKSPACE:
        return _format_spreadsheet(value)
    if kind in {AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO}:
        return _format_ontology_workspace(value)
    if kind == AssetKind.APP_WORKSPACE:
        return _format_app_workspace(value)
    if kind == AssetKind.PUBLISHED_DATASET:
        return _format_publication(value)
    if kind == AssetKind.TRANSFORM:
        return _format_transform(value)
    if kind == AssetKind.CONVERSATION:
        return _format_conversation(value)
    if kind == AssetKind.WORKFLOW_AUTOMATION:
        return _format_workflow_automation(value)
    return None


def _format_app_workspace(locator: dict[str, Any]) -> str:
    detail = locator.get("path") or locator.get("dependency")
    return f"App > {detail}" if detail else "App"


def _format_connector(locator: dict[str, Any]) -> str:
    parts = ["Connector"]
    for key, label in (
        ("stream", "stream"),
        ("table_name", "table"),
        ("record_id", "record"),
        ("batch_id", "batch"),
        ("sync_id", "sync"),
        ("run_id", "run"),
        ("json_pointer", "JSON"),
    ):
        if key in locator:
            value = str(locator[key])
            if key in {"sync_id", "run_id"}:
                value = value[:8]
            parts.append(f"{label} {value}")
    return " > ".join(parts)


def _format_file(locator: dict[str, Any]) -> str:
    parts = ["File"]
    if "filename" in locator:
        parts.append(str(locator["filename"]))
    if "sheet_name" in locator:
        parts.append(f"sheet {locator['sheet_name']}")
    elif "sheet_index" in locator:
        parts.append(f"sheet {locator['sheet_index']}")
    if "table_index" in locator:
        parts.append(f"table {locator['table_index']}")
    if "surface" in locator:
        parts.append(str(locator["surface"]).replace("_", " "))
    if "page_number" in locator:
        parts.append(f"page {locator['page_number']}")
    if "start_byte" in locator or "end_byte" in locator:
        start = locator.get("start_byte", 0)
        end = locator.get("end_byte")
        parts.append(f"bytes {start}-{end}" if end is not None else f"bytes {start}+")
    if "json_pointer" in locator:
        parts.append(f"JSON {locator['json_pointer']}")
    return " > ".join(parts)


def _format_video(locator: dict[str, Any]) -> str:
    parts = ["Video"]
    if "start_seconds" in locator:
        start = locator["start_seconds"]
        end = locator.get("end_seconds")
        parts.append(f"{start:g}-{end:g}s" if end is not None else f"{start:g}s")
    if "annotation_id" in locator:
        parts.append(f"annotation {str(locator['annotation_id'])[:8]}")
    if "surface" in locator:
        parts.append(str(locator["surface"]))
    return " > ".join(parts)


def _format_document(locator: dict[str, Any]) -> str:
    parts = ["Document"]
    if "workspace_path" in locator:
        parts.append(str(locator["workspace_path"]))
    if "sheet_name" in locator:
        parts.append(f"sheet {locator['sheet_name']}")
    elif "sheet_index" in locator:
        parts.append(f"sheet {locator['sheet_index']}")
    if "table_index" in locator:
        parts.append(f"table {locator['table_index']}")
    if "page_number" in locator:
        parts.append(f"page {locator['page_number']}")
    if "paragraph_id" in locator:
        parts.append(f"paragraph {locator['paragraph_id']}")
    if "chunk_index" in locator:
        parts.append(f"chunk {locator['chunk_index']}")
    if "chunk_id" in locator:
        parts.append(f"chunk {str(locator['chunk_id'])[:8]}")
    if "element_id" in locator:
        parts.append(f"element {locator['element_id']}")
    if "json_pointer" in locator:
        parts.append(f"JSON {locator['json_pointer']}")
    if "start_offset" in locator:
        parts.append(f"chars {locator['start_offset']}-{locator['end_offset']}")
    if len(parts) == 1 and "workspace_document_id" in locator:
        parts.append(f"attachment {str(locator['workspace_document_id'])[:8]}")
    return " > ".join(parts)


def _format_datatable(locator: dict[str, Any]) -> str:
    parts = ["Table"]
    if "cell" in locator:
        cell = locator["cell"]
        row = cell.get("row_id", cell.get("row_key"))
        parts.append(f"row {row}")
        parts.append(str(cell["column"]))
        return " > ".join(parts)
    if "row_ids" in locator:
        rows = locator["row_ids"]
        parts.append(f"row {rows[0]}" if len(rows) == 1 else f"{len(rows)} rows")
    if "row_range" in locator:
        start, end = locator["row_range"]
        parts.append(f"rows {start}-{end}")
    if "row_key" in locator:
        parts.append(f"row {locator['row_key']}")
    if "column" in locator:
        parts.append(str(locator["column"]))
    if "columns" in locator:
        cols = locator["columns"]
        parts.append(str(cols[0]) if len(cols) == 1 else f"{len(cols)} columns")
    if "layer_id" in locator:
        parts.append(f"layer {locator['layer_id']}")
    if "feature_id" in locator:
        parts.append(f"feature {locator['feature_id']}")
    if "table_index" in locator:
        parts.append(f"table {locator['table_index']}")
    if "transaction_id" in locator:
        parts.append(f"snapshot {str(locator['transaction_id'])[:8]}")
    return " > ".join(parts)


def _format_entity(locator: dict[str, Any]) -> str:
    parts = ["Entity"]
    if "property" in locator:
        parts.append(str(locator["property"]))
    if "properties" in locator:
        props = locator["properties"]
        parts.append(str(props[0]) if len(props) == 1 else f"{len(props)} properties")
    if "relationship_id" in locator:
        parts.append(f"relationship {str(locator['relationship_id'])[:8]}")
    if "relationship_property" in locator:
        parts.append(str(locator["relationship_property"]))
    return " > ".join(parts)


def _format_relationship(locator: dict[str, Any]) -> str:
    parts = ["Relationship"]
    if "property" in locator:
        parts.append(str(locator["property"]))
    if "properties" in locator:
        properties = locator["properties"]
        parts.append(
            str(properties[0]) if len(properties) == 1 else f"{len(properties)} properties"
        )
    return " > ".join(parts)


def _format_tabular_ontology_mapping(locator: dict[str, Any]) -> str:
    parts = ["Ontology mapping"]
    for key, label in (
        ("source_column", "column"),
        ("target_property", "property"),
        ("relationship_type", "relationship"),
        ("rule_id", "rule"),
        ("mapping_id", "mapping"),
        ("profile_id", "profile"),
    ):
        if key in locator:
            value = str(locator[key])
            if key in {"mapping_id", "profile_id"}:
                value = value[:8]
            parts.append(f"{label} {value}")
    return " > ".join(parts)


def _format_network_graph_projection(locator: dict[str, Any]) -> str:
    parts = ["Network projection"]
    for key, label in (
        ("entity_id", "entity"),
        ("node_id", "node"),
        ("edge_id", "edge"),
        ("projection_id", "projection"),
    ):
        if key in locator:
            parts.append(f"{label} {str(locator[key])[:8]}")
    return " > ".join(parts)


def _format_network_mapping(locator: dict[str, Any]) -> str:
    parts = ["Network mapping"]
    for key, label in (
        ("node_id", "node"),
        ("edge_id", "edge"),
        ("column", "column"),
        ("rule_id", "rule"),
        ("node_table", "node table"),
        ("edge_table", "edge table"),
    ):
        if key in locator:
            value = str(locator[key])
            if key in {"node_table", "edge_table"}:
                value = value[:8]
            parts.append(f"{label} {value}")
    if "columns" in locator:
        cols = locator["columns"]
        parts.append(str(cols[0]) if len(cols) == 1 else f"{len(cols)} columns")
    return " > ".join(parts)


def _format_network(locator: dict[str, Any]) -> str:
    for key, label in (
        ("node_id", "node"),
        ("entity_id", "entity"),
        ("edge_id", "edge"),
        ("pin_id", "pin"),
    ):
        if key in locator:
            return f"Graph > {label} {str(locator[key])[:8]}"
    return "Graph"


def _format_spreadsheet(locator: dict[str, Any]) -> str:
    parts = ["Spreadsheet"]
    if "sheet" in locator:
        parts.append(str(locator["sheet"]))
    if "range" in locator:
        parts.append(str(locator["range"]))
    if "cell_addresses" in locator:
        cells = locator["cell_addresses"]
        parts.append(str(cells[0]) if len(cells) == 1 else f"{len(cells)} cells")
    return " > ".join(parts)


def _format_ontology_workspace(locator: dict[str, Any]) -> str:
    parts = ["Ontology"]
    if "surface" in locator:
        parts.append(str(locator["surface"]).replace("_", " "))
    if "entity_type" in locator:
        parts.append(f"entity type {locator['entity_type']}")
    if "object_type" in locator:
        parts.append(f"object {locator['object_type']}")
    if "relationship_type" in locator:
        parts.append(f"relationship {locator['relationship_type']}")
    if "action_type" in locator:
        parts.append(f"action {locator['action_type']}")
    if "operation_type_id" in locator:
        parts.append(f"operation {str(locator['operation_type_id'])[:8]}")
    if "extraction_batch_id" in locator:
        parts.append(f"batch {str(locator['extraction_batch_id'])[:8]}")
    if "resolution_run_id" in locator:
        parts.append(f"run {str(locator['resolution_run_id'])[:8]}")
    if "embedding_reconcile_run_id" in locator:
        parts.append(f"embedding reconcile {str(locator['embedding_reconcile_run_id'])[:8]}")
    if "profile_id" in locator:
        parts.append(f"profile {str(locator['profile_id'])[:8]}")
    if "mapping_id" in locator:
        parts.append(f"mapping {str(locator['mapping_id'])[:8]}")
    if "materialization_run_id" in locator:
        parts.append(f"materialization {str(locator['materialization_run_id'])[:8]}")
    if "settings_path" in locator:
        parts.append(f"settings {locator['settings_path']}")
    return " > ".join(parts)


def _format_publication(locator: dict[str, Any]) -> str:
    parts = ["Publication"]
    if "section" in locator:
        parts.append(str(locator["section"]))
    if "page_number" in locator:
        parts.append(f"page {locator['page_number']}")
    if "fragment_id" in locator:
        parts.append(f"fragment {locator['fragment_id']}")
    return " > ".join(parts)


def _format_transform(locator: dict[str, Any]) -> str:
    parts = ["Transform"]
    for key in ("step", "input_name", "output_name"):
        if key in locator:
            parts.append(str(locator[key]))
    return " > ".join(parts)


def _format_conversation(locator: dict[str, Any]) -> str:
    parts = ["Conversation"]
    if "turn_index" in locator:
        parts.append(f"turn {locator['turn_index']}")
    if "message_id" in locator:
        parts.append(f"message {locator['message_id']}")
    if "tool_call_id" in locator:
        parts.append(f"tool {locator['tool_call_id']}")
    if "claim_id" in locator:
        parts.append(f"claim {locator['claim_id']}")
    if "start_offset" in locator and "end_offset" in locator:
        parts.append(f"chars {locator['start_offset']}-{locator['end_offset']}")
    return " > ".join(parts)


def _format_workflow_automation(locator: dict[str, Any]) -> str:
    parts = ["Pipeline"]
    if "surface" in locator:
        parts.append(str(locator["surface"]))
    if "node_key" in locator:
        parts.append(f"node {locator['node_key']}")
    if "node_type" in locator and "node_key" not in locator:
        parts.append(str(locator["node_type"]))
    if "run_id" in locator:
        parts.append(f"run {str(locator['run_id'])[:8]}")
    if "run_node_id" in locator:
        parts.append(f"step {str(locator['run_node_id'])[:8]}")
    if "output_role" in locator:
        parts.append(f"output {locator['output_role']}")
    if "function_id" in locator:
        parts.append(f"function {str(locator['function_id'])[:8]}")
    if "agent_task_id" in locator:
        parts.append(f"agent task {str(locator['agent_task_id'])[:8]}")
    if "trigger_key" in locator:
        parts.append(f"trigger {locator['trigger_key']}")
    if "config_path" in locator:
        parts.append(f"config {locator['config_path']}")
    if "context_asset_id" in locator:
        parts.append(f"context {str(locator['context_asset_id'])[:8]}")
    return " > ".join(parts)


def _json_fallback(locator: Mapping[str, Any] | None) -> str | None:
    if not locator:
        return None
    try:
        dump = json.dumps(dict(locator), separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError):
        return None
    return dump if len(dump) <= 64 else f"{dump[:61]}..."


__all__ = ["format_locator_breadcrumb"]
