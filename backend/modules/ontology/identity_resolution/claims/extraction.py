"""Source-agnostic identifier extraction from entity properties and locators."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.modules.ontology.identity_resolution.claims.configured_properties import (
    configured_property_claim,
)
from backend.modules.ontology.identity_resolution.claims.embedded_claims import (
    extract_embedded_identifier_claims,
)
from backend.modules.ontology.identity_resolution.types import (
    _NAMESPACE_ALIAS_TO_NAME,
    DEFAULT_HARD_NAMESPACES_BY_TYPE,
    DEFAULT_WEAK_NAMESPACES_BY_TYPE,
    ExtractedIdentifier,
    InvalidIdentityNamespaceError,
    _normalize_key,
    normalize_identifier_value,
)

_SOURCE_PATH_TOKEN_SEPARATORS = "/:"


def extract_identifier_claims_from_properties(
    *,
    entity_type_name: str,
    properties: dict[str, Any] | None,
    configured_namespaces: Iterable[str] = (),
) -> list[ExtractedIdentifier]:
    """Extract namespace claims from property bags without source-specific rules."""

    claims: dict[tuple[str, str], ExtractedIdentifier] = {}
    allowed_embedded_namespaces = default_allowed_namespaces_for_entity_type(entity_type_name)
    configured = frozenset(configured_namespaces)
    for path, value in _flatten_properties(properties or {}):
        key = _normalize_key(path.rsplit(".", 1)[-1])
        namespace_name = _NAMESPACE_ALIAS_TO_NAME.get(key)
        if namespace_name is not None and namespace_name not in allowed_embedded_namespaces:
            namespace_name = None
        values = value if isinstance(value, list) else [value]
        for raw_value in values:
            if key in configured:
                configured_claim = configured_property_claim(
                    namespace_name=key, raw_value=raw_value, source_path=path
                )
                if configured_claim is not None:
                    claims[(key, configured_claim.normalized_value)] = configured_claim
            if namespace_name is not None:
                try:
                    normalized_value = normalize_identifier_value(namespace_name, raw_value)
                except InvalidIdentityNamespaceError:
                    pass
                else:
                    claims[(namespace_name, normalized_value)] = ExtractedIdentifier(
                        namespace_name=namespace_name,
                        raw_value=str(raw_value),
                        normalized_value=normalized_value,
                        source_path=path,
                        source="entity.properties",
                    )
            if isinstance(raw_value, str) and allowed_embedded_namespaces:
                for claim in extract_embedded_identifier_claims(
                    raw_value,
                    source_path=path,
                    allowed_namespaces=allowed_embedded_namespaces,
                ):
                    claims[(claim.namespace_name, claim.normalized_value)] = claim
    return list(claims.values())


def extract_identifier_claims_from_source_path(
    *,
    entity_type_name: str,
    source_path: str | None,
) -> list[ExtractedIdentifier]:
    """Extract typed identifier claims from source locators without merge decisions."""

    if not source_path:
        return []
    allowed_namespaces = default_allowed_namespaces_for_entity_type(entity_type_name)
    if not allowed_namespaces:
        return []

    claims: dict[tuple[str, str], ExtractedIdentifier] = {}
    tokens = _source_path_tokens(source_path)
    for index, token in enumerate(tokens[:-1]):
        namespace_name = _NAMESPACE_ALIAS_TO_NAME.get(_normalize_key(token))
        if namespace_name is None or namespace_name not in allowed_namespaces:
            continue
        raw_value = _strip_source_path_value_suffix(tokens[index + 1])
        try:
            normalized_value = normalize_identifier_value(namespace_name, raw_value)
        except InvalidIdentityNamespaceError:
            continue
        claims[(namespace_name, normalized_value)] = ExtractedIdentifier(
            namespace_name=namespace_name,
            raw_value=raw_value,
            normalized_value=normalized_value,
            source_path=source_path,
            source="source_asset.source_path",
        )
    return list(claims.values())


def default_allowed_namespaces_for_entity_type(entity_type_name: str) -> set[str]:
    normalized = _normalize_key(entity_type_name)
    return {
        *DEFAULT_HARD_NAMESPACES_BY_TYPE.get(normalized, ()),
        *DEFAULT_WEAK_NAMESPACES_BY_TYPE.get(normalized, ()),
    }


def _source_path_tokens(source_path: str) -> list[str]:
    tokens: list[str] = []
    current: list[str] = []
    for char in source_path:
        if char in _SOURCE_PATH_TOKEN_SEPARATORS:
            if current:
                tokens.append("".join(current))
                current = []
            continue
        current.append(char)
    if current:
        tokens.append("".join(current))
    return tokens


def _strip_source_path_value_suffix(value: str) -> str:
    for suffix in (".txt", ".json", ".jsonl", ".csv", ".tsv", ".xml", ".html", ".pdf"):
        if value.lower().endswith(suffix):
            return value[: -len(suffix)]
    return value


def _flatten_properties(
    properties: dict[str, Any],
    *,
    prefix: str = "",
) -> Iterable[tuple[str, Any]]:
    for key, value in properties.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            yield from _flatten_properties(value, prefix=path)
        else:
            yield path, value


__all__ = [
    "default_allowed_namespaces_for_entity_type",
    "extract_identifier_claims_from_properties",
    "extract_identifier_claims_from_source_path",
]
