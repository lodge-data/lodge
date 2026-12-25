"""A refresh identity for typed values, independent of unchanged graph topology."""

from __future__ import annotations

import hashlib
from typing import Any

PROPERTY_REVISION_KEY = "property_value_refresh_revision"


def property_revision(projection: Any) -> str:
    # Pre-upgrade projections can build a first version; old artifacts without
    # this explicit identity still miss. Artifact metadata writes do not rotate it.
    return str((projection.metadata_json or {}).get(PROPERTY_REVISION_KEY) or "initial")


def property_artifact_matches(
    artifact: dict[str, Any], projection: Any, *, property_filtered: bool = False
) -> bool:
    return (artifact.get("color_property_key") is None and not property_filtered) or (
        artifact.get(PROPERTY_REVISION_KEY) == property_revision(projection)
    )


def artifact_request_signature(
    projection: Any, color_property: str | None, filters: Any = None
) -> str:
    if color_property is None and not (filters and filters.prop):
        return projection.graph_signature
    return hashlib.sha256(
        f"{projection.graph_signature}:{property_revision(projection)}".encode()
    ).hexdigest()
