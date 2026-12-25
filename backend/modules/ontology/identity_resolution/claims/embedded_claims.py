"""Typed identifier extraction from source-provided string fields."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable

from backend.modules.ontology.identity_resolution.types import (
    _NAMESPACE_ALIAS_TO_NAME,
    ExtractedIdentifier,
    InvalidIdentityNamespaceError,
    normalize_identifier_value,
)

_LABEL_SEPARATOR = r"[\s_:-]+"
_VALUE_RE = re.compile(r"[^\s;,|]+")


def extract_embedded_identifier_claims(
    value: str,
    *,
    source_path: str,
    allowed_namespaces: set[str],
) -> Iterable[ExtractedIdentifier]:
    text = value.strip()
    if not text:
        return []

    claims: list[ExtractedIdentifier] = []
    lower_text = text.lower()
    for namespace_name, pattern in _embedded_identifier_patterns(tuple(sorted(allowed_namespaces))):
        for match in pattern.finditer(lower_text):
            raw_value = text[match.start("value") : match.end("value")]
            try:
                normalized_value = normalize_identifier_value(namespace_name, raw_value)
            except InvalidIdentityNamespaceError:
                continue
            claims.append(
                ExtractedIdentifier(
                    namespace_name=namespace_name,
                    raw_value=raw_value,
                    normalized_value=normalized_value,
                    source_path=source_path,
                    source="entity.properties.embedded_identifier",
                )
            )
    return claims


@lru_cache(maxsize=128)
def _embedded_identifier_patterns(
    allowed_namespaces: tuple[str, ...],
) -> tuple[tuple[str, re.Pattern[str]], ...]:
    allowed = set(allowed_namespaces)
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for alias, namespace_name in _NAMESPACE_ALIAS_TO_NAME.items():
        if namespace_name not in allowed:
            continue
        alias_pattern = re.escape(alias.lower()).replace(r"\_", _LABEL_SEPARATOR)
        patterns.append(
            (
                namespace_name,
                re.compile(
                    rf"(?<![a-z0-9])(?:id{_LABEL_SEPARATOR})?{alias_pattern}"
                    rf"(?:[\s:=#-]+)(?P<value>{_VALUE_RE.pattern})",
                    re.IGNORECASE,
                ),
            )
        )
    return tuple(patterns)
