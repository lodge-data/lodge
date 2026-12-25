"""Resume an interrupted resolution cycle with audited runtime tuning."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException

from backend.api.admin_entity.resolution_run_reads import (
    EntityResolutionRunRead,
    run_to_read,
)
from backend.api.admin_entity.resolution_run_requests import EntityResolutionRunResume
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionRunLease
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution import InvalidResolutionContractError
from backend.modules.ontology.identity_resolution.runs.run_tuning import (
    RUNTIME_TUNING_KEY,
    validated_runtime_blocking_settings,
)
from backend.modules.project_branches.scope_refusals import (
    cross_scope_write_detail,
    main_row_hidden_from_branch,
)
from backend.workers.entity_resolution import enqueue_entity_resolution_run

router = APIRouter(prefix="/admin/entity-resolution-runs", tags=["admin", "ontology"])


@router.post("/{run_id}/resume", response_model=EntityResolutionRunRead)
def resume_resolution_run(
    run_id: uuid.UUID,
    body: EntityResolutionRunResume,
    user: AuthUser = Depends(get_current_user),
) -> EntityResolutionRunRead:
    """Requeue an interrupted cycle after recording a run-local ANN ceiling."""

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    now = utcnow()
    with get_session() as session:
        # A Main run is hidden from a branch; find it so the refusal can say why.
        row = session.get(
            EntityResolutionRun, run_id, with_for_update=True
        ) or main_row_hidden_from_branch(session, EntityResolutionRun, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        verify_project_capability(
            session,
            row.project_id,
            user,
            required_capability="ontology.identity_resolution.configure",
        )
        project = verify_project_access(session, row.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if row.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        refusal = cross_scope_write_detail(row, noun="entity resolution run", action="resume it")
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
        if row.status != RESOLUTION_RUN_RUNNING:
            raise HTTPException(
                status_code=409,
                detail=f"entity resolution run is {row.status} and cannot be resumed",
            )
        lease = session.get(EntityResolutionRunLease, run_id, with_for_update=True)
        if lease is not None and lease.expires_at > now:
            raise HTTPException(
                status_code=409,
                detail="entity resolution run still has an active worker lease",
            )
        contract = session.get(EntityResolutionContract, row.contract_id)
        if contract is None:
            raise HTTPException(status_code=409, detail="entity resolution contract is missing")
        try:
            validated_runtime_blocking_settings(
                contract=contract,
                embedding_reservoir_ceiling=body.embedding_reservoir_ceiling,
            )
        except (InvalidResolutionContractError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        metadata = dict(row.metadata_json or {})
        cycle = dict(metadata.get("resolution_cycle") or {})
        event = {
            "embedding_reservoir_ceiling": body.embedding_reservoir_ceiling,
            "updated_at": now.isoformat(),
            "updated_by": str(actor_id) if actor_id is not None else None,
        }
        history = list(metadata.get("runtime_tuning_history") or [])
        row.metadata_json = {
            **metadata,
            RUNTIME_TUNING_KEY: event,
            "runtime_tuning_history": [*history, event],
            "resolution_cycle": {**cycle, "state": "queued"},
        }
        row.status = RESOLUTION_RUN_QUEUED
        row.error_text = None
        row.completed_at = None
        row.progress = {
            "stage": "queued",
            "detail": {"completed_passes": len(cycle.get("passes") or [])},
        }
        session.add(row)
        session.commit()
        session.refresh(row)
        read = run_to_read(row)
    enqueue_entity_resolution_run(run_id=read.id)
    return read
