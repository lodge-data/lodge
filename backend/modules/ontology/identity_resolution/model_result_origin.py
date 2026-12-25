"""Server-owned descriptive origin retained when mutable review links are promoted."""

import uuid
from collections.abc import Mapping
from typing import Any

from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.model_result_errors import ModelResultWithheld

MODEL_RESULT_ORIGIN = "__lodge_managed_model_origin"
_SCHEMA = "lodge.m2.result_origin.v1"


def model_origin_for_run(run: EntityResolutionRun) -> dict[str, Any] | None:
    """Copy the admitted identity; this descriptor grants no inference or read authority."""
    authority = (run.metadata_json or {}).get("model_requester_authority")
    if authority is None:
        return None
    scope = {
        "project_id": str(run.project_id),
        "tenant_id": str(run.tenant_id) if run.tenant_id is not None else None,
        "project_branch_id": str(run.project_branch_id) if run.project_branch_id else None,
        "contract_id": str(run.contract_id),
        "contract_version": run.contract_version,
    }
    if not isinstance(authority, dict) or any(authority.get(k) != v for k, v in scope.items()):
        raise ModelResultWithheld(
            409, "The original managed model execution identity is unavailable"
        )
    pins = authority.get("pins")
    if not isinstance(pins, list) or len(pins) != 1 or not isinstance(pins[0], dict):
        raise ModelResultWithheld(409, "The original managed model pin is unavailable")
    pin = pins[0]
    try:
        for key in ("model_id", "model_version_id", "deployment_id"):
            uuid.UUID(str(pin[key]))
        artifact = pin["artifact_sha256"]
        if not isinstance(artifact, str) or len(artifact) != 64:
            raise ValueError
        int(artifact, 16)
        if pin["embedding_version"] != f"model-asset-{pin['model_version_id']}-{artifact[:12]}":
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ModelResultWithheld(409, "The original managed model pin is invalid") from None
    return {
        "schema": _SCHEMA,
        "run_id": str(run.id),
        **scope,
        **{
            key: pin[key]
            for key in (
                "model_id",
                "model_version_id",
                "deployment_id",
                "embedding_version",
                "artifact_sha256",
            )
        },
    }


def read_model_origin(metadata: Mapping[str, Any] | None) -> dict[str, Any] | None:
    origin = (metadata or {}).get(MODEL_RESULT_ORIGIN)
    if origin is None:
        return None
    if not isinstance(origin, dict) or origin.get("schema") != _SCHEMA:
        raise ModelResultWithheld(409, "The original managed model result identity is invalid")
    return dict(origin)


def public_result_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    return {key: value for key, value in (metadata or {}).items() if key != MODEL_RESULT_ORIGIN}
