"""Reviewed customer API operations shared by runtime auth and OpenAPI generation."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

_MANIFEST_PATH = Path(__file__).with_name("public_api_manifest.json")
_PATH_PARAMETER = re.compile(r"^\{[^{}]+\}$")


def _manifest() -> dict[str, Any]:
    return json.loads(_MANIFEST_PATH.read_text())


@lru_cache(maxsize=1)
def public_operations() -> tuple[dict[str, Any], ...]:
    payload = _manifest()
    operations = payload.get("operations")
    if payload.get("version") != 1 or not isinstance(operations, list):
        raise RuntimeError("Invalid public API manifest")
    return tuple(operations)


def public_exclusions() -> tuple[dict[str, Any], ...]:
    """Reviewed product operations outside the external automation contract."""
    return tuple(_manifest()["excluded_operations"])


def instruction_topics() -> dict[str, dict[str, Any]]:
    return _manifest()["instruction_topics"]


@lru_cache(maxsize=1)
def _compiled_operations() -> tuple[tuple[str, re.Pattern[str], dict[str, Any]], ...]:
    compiled = []
    for operation in public_operations():
        path_pattern = "/".join(
            f"(?P<{segment[1:-1]}>[^/]+)"
            if _PATH_PARAMETER.fullmatch(segment)
            else re.escape(segment)
            for segment in operation["path"].split("/")
        )
        compiled.append(
            (
                operation["method"].upper(),
                re.compile(f"^{path_pattern}$"),
                operation,
            )
        )
    return tuple(compiled)


def match_public_operation(
    method: str, path: str, path_params: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    """Return the manifest entry for this request, or ``None``.

    ``path_params`` are the parameters the router resolved. When supplied, an
    entry's placeholders must bind exactly those parameters, so a literal route
    such as ``/entities/facets`` cannot borrow the ``/entities/{entity_id}``
    entry merely because ``facets`` fills that segment.
    """
    for allowed_method, pattern, operation in _compiled_operations():
        if method.upper() != allowed_method:
            continue
        match = pattern.fullmatch(path)
        if match is None:
            continue
        if path_params is not None and match.groupdict() != {
            name: str(value) for name, value in path_params.items()
        }:
            continue
        return operation
    return None


__all__ = ["match_public_operation", "public_operations"]
