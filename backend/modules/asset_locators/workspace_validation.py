"""Locator grammars for workspace-like assets and conversation history."""

from __future__ import annotations

from typing import Any

from backend.modules.asset_locators.validation_common import (
    _CELL_RANGE_RE,
    _SHEET_NAME_RE,
    MAX_LOCATOR_ITEMS,
    LocatorValidationError,
    _copy_int,
    _copy_stable_string,
    _copy_text,
    _copy_uuid,
    _reject_unknown,
    _require_cell,
)


def validate_network_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(raw, {"node_id", "entity_id", "edge_id", "pin_id"}, role)
    out: dict[str, Any] = {}
    _copy_stable_string(raw, out, "node_id", role)
    _copy_uuid(raw, out, "entity_id", role)
    _copy_stable_string(raw, out, "edge_id", role)
    _copy_uuid(raw, out, "pin_id", role)
    return out


def validate_spreadsheet_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(raw, {"sheet", "range", "cell_addresses"}, role)
    out: dict[str, Any] = {}
    if "sheet" in raw:
        sheet = raw["sheet"]
        if not isinstance(sheet, str) or not _SHEET_NAME_RE.fullmatch(sheet):
            raise LocatorValidationError(f"{role}.sheet is malformed")
        out["sheet"] = sheet
    if "range" in raw:
        cell_range = raw["range"]
        if not isinstance(cell_range, str) or not _CELL_RANGE_RE.fullmatch(cell_range):
            raise LocatorValidationError(f"{role}.range is malformed")
        out["range"] = cell_range
    if "cell_addresses" in raw:
        cells = raw["cell_addresses"]
        if not isinstance(cells, list) or len(cells) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role}.cell_addresses must be a list with at most {MAX_LOCATOR_ITEMS} entries"
            )
        out["cell_addresses"] = [
            _require_cell(value, f"{role}.cell_addresses[]") for value in cells
        ]
    return out


def validate_publication_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(raw, {"section", "fragment_id", "page_number"}, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "section", role, max_length=256)
    _copy_stable_string(raw, out, "fragment_id", role)
    _copy_int(raw, out, "page_number", role, min_value=1)
    return out


def validate_transform_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(raw, {"input_name", "output_name", "step"}, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "input_name", role, max_length=256)
    _copy_text(raw, out, "output_name", role, max_length=256)
    _copy_text(raw, out, "step", role, max_length=256)
    return out


def validate_web_corpus_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(raw, {"fetch_id", "url_id", "source_version"}, role)
    out: dict[str, Any] = {}
    _copy_stable_string(raw, out, "fetch_id", role)
    _copy_stable_string(raw, out, "url_id", role)
    _copy_stable_string(raw, out, "source_version", role)
    return out


def validate_conversation_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "message_id",
        "turn_index",
        "tool_call_id",
        "claim_id",
        "start_offset",
        "end_offset",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_stable_string(raw, out, "message_id", role)
    _copy_int(raw, out, "turn_index", role)
    _copy_stable_string(raw, out, "tool_call_id", role)
    _copy_stable_string(raw, out, "claim_id", role)
    _copy_int(raw, out, "start_offset", role)
    _copy_int(raw, out, "end_offset", role)
    if ("start_offset" in out) != ("end_offset" in out):
        raise LocatorValidationError(f"{role} must include start_offset and end_offset together")
    start = out.get("start_offset")
    end = out.get("end_offset")
    if isinstance(start, int) and isinstance(end, int) and end <= start:
        raise LocatorValidationError(f"{role}.end_offset must be greater than start_offset")
    return out


def validate_workflow_automation_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "surface",
        "node_key",
        "node_type",
        "run_id",
        "run_node_id",
        "output_role",
        "function_id",
        "agent_task_id",
        "trigger_key",
        "config_path",
        "context_asset_id",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    if "surface" in raw:
        surface = raw["surface"]
        if surface not in {"definition", "canvas", "settings", "node", "run", "output"}:
            raise LocatorValidationError(f"{role}.surface is not a supported workflow surface")
        out["surface"] = surface
    _copy_text(raw, out, "node_key", role, max_length=256)
    _copy_text(raw, out, "node_type", role, max_length=256)
    _copy_uuid(raw, out, "run_id", role)
    _copy_uuid(raw, out, "run_node_id", role)
    _copy_text(raw, out, "output_role", role, max_length=256)
    _copy_uuid(raw, out, "function_id", role)
    _copy_uuid(raw, out, "agent_task_id", role)
    _copy_text(raw, out, "trigger_key", role, max_length=256)
    _copy_text(raw, out, "config_path", role, max_length=1024)
    _copy_uuid(raw, out, "context_asset_id", role)
    return out


__all__ = [
    "validate_conversation_locator",
    "validate_network_locator",
    "validate_publication_locator",
    "validate_spreadsheet_locator",
    "validate_transform_locator",
    "validate_web_corpus_locator",
    "validate_workflow_automation_locator",
]
