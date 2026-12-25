from __future__ import annotations

from typing import Any

from backend.modules.asset_locators.validation_common import (
    LocatorValidationError,
    _copy_stable_string,
    _copy_text,
    _copy_uuid,
    _reject_unknown,
)


def validate_ontology_workspace_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "surface",
        "entity_type",
        "relationship_type",
        # The retired Operations workspace's grammar, absorbed wholesale so
        # locators written before the merge still validate. "object_type" is
        # its spelling of "entity_type"; both are accepted rather than
        # rewritten, because a stored locator is a historical record.
        "object_type",
        "action_type",
        "operation_type_id",
        "extraction_batch_id",
        "resolution_run_id",
        "embedding_reconcile_run_id",
        "profile_id",
        "mapping_id",
        "materialization_run_id",
        "settings_path",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    if "surface" in raw:
        surface = raw["surface"]
        if surface not in {
            "vocabulary",
            "validation",
            "runs",
            "settings",
            "tabular",
            "action",
            "model",
            "object",
        }:
            raise LocatorValidationError(f"{role}.surface is not a supported ontology surface")
        out["surface"] = surface
    _copy_stable_string(raw, out, "entity_type", role)
    _copy_stable_string(raw, out, "relationship_type", role)
    _copy_stable_string(raw, out, "object_type", role)
    _copy_stable_string(raw, out, "action_type", role)
    _copy_uuid(raw, out, "operation_type_id", role)
    _copy_uuid(raw, out, "extraction_batch_id", role)
    _copy_uuid(raw, out, "resolution_run_id", role)
    _copy_uuid(raw, out, "embedding_reconcile_run_id", role)
    _copy_uuid(raw, out, "profile_id", role)
    _copy_uuid(raw, out, "mapping_id", role)
    _copy_uuid(raw, out, "materialization_run_id", role)
    _copy_text(raw, out, "settings_path", role, max_length=1024)
    return out


__all__ = ["validate_ontology_workspace_locator"]
