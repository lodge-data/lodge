"""Mapping-config validation for the LLM ontology proposer."""

from __future__ import annotations

import logging
from typing import Any, Optional

from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.tabular_mapping import _is_lodge_metadata_column, _slug
from backend.modules.ontology.tabular_mapping.common import _property_slug

logger = logging.getLogger(__name__)

_REQUIRED_KEYS = {
    "entity_type",
    "display_name",
    "identity_columns",
    "name_column",
    "property_mappings",
}
_ALLOWED_PROPERTY_TYPES = {"string", "number", "boolean", "datetime", "date", "json"}


def _validate_and_normalise_with_reason(
    parsed: dict[str, Any], *, profile: TabularOntologyProfile
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Strict validation against the expected mapping_config shape."""
    if not _REQUIRED_KEYS.issubset(parsed.keys()):
        missing = sorted(_REQUIRED_KEYS - parsed.keys())
        logger.warning("LLM proposer response missing required keys: %s", missing)
        return None, f"AI response missing required keys: {', '.join(missing)}."

    column_names = {str(c.get("name")) for c in profile.column_profiles}

    entity_type = _slug(str(parsed.get("entity_type") or ""))
    if not entity_type:
        logger.warning("LLM proposer returned empty entity_type.")
        return None, "AI returned an empty entity_type."

    display_name = str(parsed.get("display_name") or entity_type).strip()
    if not display_name:
        display_name = entity_type

    identity_raw = parsed.get("identity_columns")
    if not isinstance(identity_raw, list) or not identity_raw:
        logger.warning("LLM proposer identity_columns must be a non-empty list.")
        return None, "AI returned an empty or non-list identity_columns."
    identity: list[str] = []
    for col in identity_raw:
        if not isinstance(col, str) or col not in column_names:
            logger.warning(
                "LLM proposer identity column %r not in profile (have %s).",
                col,
                sorted(column_names)[:8],
            )
            return None, (f"AI proposed identity column {col!r} which doesn't exist on this table.")
        identity.append(col)

    name_column_raw = parsed.get("name_column")
    name_column: Optional[str]
    if name_column_raw is None:
        name_column = None
    elif not isinstance(name_column_raw, str):
        logger.warning("LLM proposer name_column must be a string or null.")
        return None, "AI returned a non-string name_column."
    elif name_column_raw not in column_names:
        logger.warning("LLM proposer name_column %r not in profile.", name_column_raw)
        return None, (
            f"AI proposed name_column {name_column_raw!r} which doesn't exist on this table."
        )
    else:
        name_column = name_column_raw

    property_raw = parsed.get("property_mappings")
    if not isinstance(property_raw, list):
        logger.warning("LLM proposer property_mappings must be a list.")
        return None, "AI returned a non-list property_mappings."
    properties: list[dict[str, str]] = []
    for entry in property_raw:
        if not isinstance(entry, dict):
            logger.warning("LLM proposer property entry not an object: %r", entry)
            return None, "AI returned a property entry that wasn't an object."
        column = entry.get("column")
        if not isinstance(column, str) or column not in column_names:
            logger.warning("LLM proposer property column %r not in profile.", column)
            return None, (
                f"AI proposed property column {column!r} which doesn't exist on this table."
            )
        if column in identity or column == name_column:
            continue
        if _is_lodge_metadata_column(column):
            continue
        prop_type = str(entry.get("type") or "string")
        if prop_type not in _ALLOWED_PROPERTY_TYPES:
            logger.warning(
                "LLM proposer property type %r not allowed (allowed: %s).",
                prop_type,
                sorted(_ALLOWED_PROPERTY_TYPES),
            )
            return None, (
                f"AI proposed property type {prop_type!r}; allowed: "
                f"{', '.join(sorted(_ALLOWED_PROPERTY_TYPES))}."
            )
        prop_name = _property_slug(str(entry.get("property") or column))
        if not prop_name:
            prop_name = _property_slug(column)
        properties.append({"property": prop_name, "column": column, "type": prop_type})

    return (
        {
            "entity_type": entity_type,
            "display_name": display_name,
            "identity_columns": identity,
            "name_column": name_column,
            "property_mappings": properties,
            "relationship_mappings": [],
            "schema_fingerprint": profile.schema_fingerprint,
        },
        None,
    )
