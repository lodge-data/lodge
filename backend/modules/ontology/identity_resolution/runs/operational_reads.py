"""Safe job status when original resolution result inputs are unavailable."""

from __future__ import annotations

from typing import Any

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.model_result_origin import MODEL_RESULT_ORIGIN
from backend.modules.ontology.identity_resolution.runs.progress import RESOLUTION_PROGRESS_STAGES


def is_model_run(session, run) -> bool:
    """Only a readable non-model setup without retained origin is unprotected."""
    if any(key in (run.metadata_json or {}) for key in (MODEL_REQUESTER_KEY, MODEL_RESULT_ORIGIN)):
        return True
    contract = session.get(EntityResolutionContract, run.contract_id)
    if contract is None or uses_model_asset(contract.splink_blocking_config or {}):
        return True
    from backend.modules.ontology.identity_resolution.model_result_access import _has_input_uses

    return _has_input_uses(session, [run])


def operational_run_fields(run) -> dict:
    """Preserve controls and stage, with no invented numeric result or private detail."""
    progress = run.progress or {}
    stage = progress.get("stage")
    if stage not in {*RESOLUTION_PROGRESS_STAGES, "queued", "pending", "cancelled", "failed"}:
        stage = run.status
    return {
        "counts": {"withheld": True},
        "progress": {"stage": stage, "results_withheld": True},
        "error_text": "The job failed. Result details are withheld."
        if run.status == "failed"
        else None,
        "metadata_json": {"results_withheld": True},
        "execution_state": run.status,
        "results_withheld": True,
    }


def resolution_run_payload(
    run: EntityResolutionRun, *, operational_only: bool = False
) -> dict[str, Any]:
    """Compact status payload for agents polling resolution work.

    Full run metadata can contain large diagnostics and candidate summaries.
    Returning it for every list row can exhaust the tool-result budget and hide
    the statuses the caller was trying to inspect; ``get_resolution_run_detail``
    serves the diagnostics for one run instead.
    """

    payload = {
        "id": str(run.id),
        "contract_id": str(run.contract_id),
        "contract_version": run.contract_version,
        "entity_type_name": run.entity_type_name,
        "status": run.status,
        "engine": run.engine,
        "counts": dict(run.counts or {}),
        "progress": dict(run.progress or {}),
        "error_text": run.error_text,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "updated_at": run.updated_at.isoformat(),
    }
    if operational_only:
        payload.update(operational_run_fields(run))
    return payload
