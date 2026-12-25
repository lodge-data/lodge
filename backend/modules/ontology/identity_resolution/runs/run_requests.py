"""Create the row that asks the resolution worker to run one contract."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import CROSS_PROJECT_RUN_JOB_KIND
from backend.modules.ontology.cross_project_resolution.access import (
    CrossProjectRunRefused,
    require_adjudicating_strategy,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    contract_requester_authority,
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    fs_revision_run_metadata,
)
from backend.modules.ontology.identity_resolution.runs.runs import (
    validated_resolution_contract,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    InvalidResolutionContractError,
)

# Enqueue-time request parameters stored in ``run.metadata_json``.
REQUESTED_METADATA_KEY = "requested"


def contract_run_metadata(contract: EntityResolutionContract, engine: str) -> dict[str, Any]:
    """Run metadata derived from the validated contract the run executes."""

    return {
        "scoring_backend": engine,
        "contract_strategy": contract.strategy,
        "candidate_storage_policy": dict(contract.candidate_storage_policy or {}),
        **fs_revision_run_metadata(),
    }


def create_queued_resolution_run(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
    actor_id: uuid.UUID | None = None,
    apply_auto_merge: bool = True,
    run_to_convergence: bool = True,
    restart_project_from_source: bool = False,
    discard_human_decisions: int | None = None,
    status: str = RESOLUTION_RUN_QUEUED,
    trigger: dict[str, object] | None = None,
    use_contract_model_delegation: bool = False,
    cross_project: dict[str, str] | None = None,
) -> EntityResolutionRun:
    """Validate and flush a new run; the caller commits it.

    ``status`` is ``queued`` (the caller enqueues the run after commit) or
    ``pending``: a request that waits for the entity type's active run to
    finish and is promoted to ``queued`` by
    ``automatic_run_promotion.promote_pending_resolution_run``. A pending row sits
    outside the one-active-root index, so writing it never waits on another
    transaction. ``trigger`` records what requested the run.
    ``cross_project`` names the target project and link type of a run that links
    this project's records to another project's (``cross_project_resolution``);
    the caller has validated both.
    """

    if status not in (RESOLUTION_RUN_QUEUED, RESOLUTION_RUN_PENDING):
        raise ValueError(f"a new resolution run starts queued or pending, not {status!r}")
    contract, engine = validated_resolution_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        contract_id=contract_id,
        entity_type_name=entity_type_name,
        actor_id=actor_id,
    )
    requested: dict[str, object] = {
        "apply_auto_merge": apply_auto_merge,
        "run_to_convergence": run_to_convergence and apply_auto_merge,
        "restart_project_from_source": restart_project_from_source,
    }
    if discard_human_decisions is not None:
        requested["discard_human_decisions"] = discard_human_decisions
    if cross_project is not None:
        try:
            require_adjudicating_strategy(contract.strategy)
        except CrossProjectRunRefused as exc:
            raise InvalidResolutionContractError(str(exc)) from exc
        requested.update(cross_project, job_kind=CROSS_PROJECT_RUN_JOB_KIND)
        requested["run_to_convergence"] = False
    if trigger:
        requested["trigger"] = dict(trigger)
    authority = (
        {
            MODEL_REQUESTER_KEY: contract_requester_authority(
                session,
                contract,
                actor_id=actor_id,
                automatic=use_contract_model_delegation,
            )
        }
        if uses_model_asset(contract.splink_blocking_config or {})
        else {}
    )
    run = EntityResolutionRun(
        tenant_id=tenant_id,
        project_id=project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=status,
        engine=engine,
        created_by=actor_id,
        counts={},
        metadata_json={
            **contract_run_metadata(contract, engine),
            "revision_first": True,
            REQUESTED_METADATA_KEY: requested,
            **authority,
        },
    )
    session.add(run)
    session.flush()
    return run


__all__ = ["REQUESTED_METADATA_KEY", "contract_run_metadata", "create_queued_resolution_run"]
