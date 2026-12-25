"""Admin API for project entity-embedding reconciles.

Preparing a resolution run means having current entity embeddings: the ANN
candidate lane blocks on them, a probabilistic contract refuses without that
lane, and entities embedded by nobody stay invisible to it. This is the surface
that makes that preparation reachable from the product instead of only from the
``ontology_entity_embeddings_reconcile`` CLI script.

The handler only validates, persists a queued row, and enqueues; the worker
embeds. Progress lands on the row for polling, and cancel is cooperative.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.entity_embedding_reconcile import EntityEmbeddingReconcileRun
from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
    EmbeddingReconcileConflictError,
    create_queued_embedding_reconcile,
    embedding_reconcile_payload,
    list_embedding_reconciles,
    request_embedding_reconcile_cancel,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/entity-embedding-reconciles", tags=["admin", "ontology"])

# Each gate below names its capability as a literal rather than through a module
# constant. ``test_route_population_lock_contract`` reads the gate calls with
# ``ast`` and cannot follow a name, so a constant records the route's population
# as "unknown" and the freeze stops covering it. The reasoning for the two names:
#
# - ``ontology.identity_resolution.configure`` (govern) queues and cancels a
#   reconcile. Reconciling embeddings is part of setting a project's identity
#   resolution up to run -- the ANN candidate lane blocks on current embeddings
#   -- so it is the same authority that configures a contract.
# - ``ontology.data.read`` (read) lists a reconcile and reads one. The payload is
#   job status and progress counts over the project's own entities; it carries no
#   resolution output, so it does not take ``ontology.identity_resolution.read``.


class EntityEmbeddingReconcileCreate(BaseModel):
    project_id: uuid.UUID


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_entity_embedding_reconcile(
    body: EntityEmbeddingReconcileCreate,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Queue a project-wide embedding reconcile and enqueue its worker."""

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(
            session,
            body.project_id,
            user,
            "ontology.identity_resolution.configure",
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        try:
            run = create_queued_embedding_reconcile(
                session,
                tenant_id=scoped_tenant_id,
                project_id=project.id,
                actor_id=actor_id,
            )
        except EmbeddingReconcileConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        payload = embedding_reconcile_payload(run)
        branch_id = run.project_branch_id
    # Enqueue after the commit so the worker can never race a not-yet-visible row.
    from backend.workers.entity_embedding_reconcile import enqueue_entity_embedding_reconcile

    enqueue_entity_embedding_reconcile(run_id=uuid.UUID(payload["id"]), project_branch_id=branch_id)
    return payload


@router.get("")
def list_entity_embedding_reconciles(
    project_id: uuid.UUID = Query(),
    limit: int = Query(default=20, ge=1, le=100),
    user: AuthUser = Depends(get_current_user),
) -> list[dict[str, Any]]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        return [
            embedding_reconcile_payload(row)
            for row in list_embedding_reconciles(
                session,
                tenant_id=scoped_tenant_id,
                project_id=project_id,
                limit=limit,
            )
        ]


@router.get("/{run_id}")
def get_entity_embedding_reconcile(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        run = session.get(EntityEmbeddingReconcileRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="embedding reconcile not found")
        verify_project_capability(
            session,
            run.project_id,
            user,
            "ontology.data.read",
            detail="embedding reconcile not found",
        )
        project = verify_project_access(session, run.project_id, user)
        if run.tenant_id != (project.tenant_id or tenant_id):
            raise HTTPException(status_code=404, detail="embedding reconcile not found")
        return embedding_reconcile_payload(run)


@router.post("/{run_id}/cancel")
def cancel_entity_embedding_reconcile(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Stop a queued or running reconcile.

    FOR UPDATE serializes against the worker's queued->running claim, so a
    cancel lands strictly before it (the claim declines the run) or after it
    (the cooperative checks stop it mid-embed) -- never in between.
    """

    tenant_id = get_tenant_id()
    with get_session() as session:
        run = session.get(EntityEmbeddingReconcileRun, run_id, with_for_update=True)
        if run is None:
            raise HTTPException(status_code=404, detail="embedding reconcile not found")
        verify_project_capability(
            session,
            run.project_id,
            user,
            "ontology.identity_resolution.configure",
            detail="embedding reconcile not found",
        )
        project = verify_project_access(session, run.project_id, user)
        if run.tenant_id != (project.tenant_id or tenant_id):
            raise HTTPException(status_code=404, detail="embedding reconcile not found")
        try:
            request_embedding_reconcile_cancel(session, run=run)
        except EmbeddingReconcileConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        return embedding_reconcile_payload(run)


__all__ = ["router"]
