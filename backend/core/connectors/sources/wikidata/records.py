"""Wikidata SPARQL binding normalization."""

from __future__ import annotations

from typing import Any, Optional


def _extract_binding_value(binding: Any) -> Any:
    if not isinstance(binding, dict):
        return None
    value = binding.get("value")
    if value is None:
        return None
    datatype = binding.get("datatype")
    if isinstance(datatype, str):
        if datatype.endswith("#integer") or datatype.endswith("#int"):
            try:
                return int(value)
            except (TypeError, ValueError):
                return value
        if datatype.endswith(("#decimal", "#double", "#float")):
            try:
                return float(value)
            except (TypeError, ValueError):
                return value
        if datatype.endswith("#boolean"):
            return value == "true"
    return value


def _row_from_binding(
    *,
    binding: dict[str, Any],
    variables: list[str],
    synced_at: str,
) -> dict[str, Any]:
    row: dict[str, Any] = {var: _extract_binding_value(binding.get(var)) for var in variables}
    row["synced_at"] = synced_at
    return row


def _pick_primary_key_var(variables: list[str], configured: Optional[str]) -> str:
    if configured and configured in variables:
        return configured
    for candidate in ("item", "entity", "id", "uri"):
        if candidate in variables:
            return candidate
    return variables[0]
