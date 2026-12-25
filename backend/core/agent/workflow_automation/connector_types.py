"""Canonical connector type ids and operator-friendly aliases."""

from __future__ import annotations

_CONNECTOR_TYPE_ALIASES: dict[str, str] = {
    "web": "web_pages",
    "web_fetch": "web_pages",
    "website_pages": "web_pages",
    "http": "http_dataset",
    "http_api": "http_dataset",
    "rest": "http_dataset",
    "rest_api": "http_dataset",
}


def canonical_connector_type(connector_type: str) -> str:
    normalized = connector_type.strip().lower().replace("-", "_").replace(" ", "_")
    return _CONNECTOR_TYPE_ALIASES.get(normalized, normalized)


def connector_type_aliases(connector_type: str) -> list[str]:
    return sorted(
        alias
        for alias, canonical in _CONNECTOR_TYPE_ALIASES.items()
        if canonical == connector_type
    )


__all__ = ["canonical_connector_type", "connector_type_aliases"]
