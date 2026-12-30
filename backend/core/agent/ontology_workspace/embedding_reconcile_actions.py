"""Entity-embedding reconcile control for the Ontology Studio.

Preparing a probabilistic resolution run means having current entity
embeddings. Without them the ANN candidate lane is blind: newly ingested,
edited, and merged entities never become candidate pairs, so the run completes
having quietly considered a fraction of the graph. These actions are how the
agent prepares that state instead of starting a run that cannot work.

Every action goes through the same service the admin REST route calls, so the
queue/report/cancel semantics are identical on both surfaces.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.provenance import provenance_marker
from backend.modules.ontology.identity_resolution.embedding_reconcile_admin import (
    EmbeddingReconcileConflictError,
    create_queued_embedding_reconcile,
    embedding_reconcile_payload,
    list_embedding_reconciles,
    request_embedding_reconcile_cancel,
)

from .shared import _ontology_definition_locator, _uuid


def reconcile_entity_embeddings(tool: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Queue the project-wide embedding reconcile and enqueue its worker."""

    from backend.workers.entity_embedding_reconcile import enqueue_entity_embedding_reconcile

    with tool._session_factory() as session:
        project = tool._require_admin_write(session)
        workspace = tool._anchor_workspace(session, tool_input)
        try:
            run = create_queued_embedding_reconcile(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                actor_id=tool._user_id,
            )
        except EmbeddingReconcileConflictError as exc:
            return {"error": str(exc)}
        session.flush()
        records = tool._record_workspace_action(
            session,
            workspace,
            action="reconcile_entity_embeddings",
            target_locator=_ontology_definition_locator(
                definition_kind="embedding_reconcile_run",
                definition_id=run.id,
                name="entity_embeddings",
            ),
        )
        session.commit()
        session.refresh(run)
        payload = embedding_reconcile_payload(run)
        branch_id = run.project_branch_id
    enqueue_entity_embedding_reconcile(
        run_id=uuid.UUID(payload["id"]),
        project_branch_id=branch_id,
    )
    return provenance_marker(
        {
            "action": "reconcile_entity_embeddings",
            "run": payload,
            "note": (
                "Queued. Wait for it with await_background_work and this run id, and check "
                "that it succeeded, before starting a probabilistic resolution run; "
                "the results map reports embedded/skipped/removed per object "
                "type."
            ),
        },
        records=records,
    )


def list_embedding_reconcile_runs(tool: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Recent reconciles, newest first, with their live progress."""

    limit = tool_input.get("limit")
    try:
        parsed_limit = min(max(int(limit), 1), 50) if limit is not None else 10
    except (TypeError, ValueError):
        return {"error": "limit must be an integer"}
    with tool._session_factory() as session:
        project = tool._require_write_access(session, required_capability="ontology.workspace.read")
        runs = [
            embedding_reconcile_payload(row)
            for row in list_embedding_reconciles(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                limit=parsed_limit,
            )
        ]
    return {"runs": runs, "count": len(runs)}


def cancel_embedding_reconcile(tool: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Stop a queued or running reconcile."""

    from backend.models.knowledge.entity_embedding_reconcile import EntityEmbeddingReconcileRun

    run_id = _uuid(tool_input.get("run_id"), "run_id")
    with tool._session_factory() as session:
        project = tool._require_admin_write(session)
        workspace = tool._anchor_workspace(session, tool_input)
        # FOR UPDATE serializes against the worker's queued->running claim,
        # matching the admin route's cancel semantics exactly.
        run = session.get(EntityEmbeddingReconcileRun, run_id, with_for_update=True)
        if run is None or run.project_id != project.id or run.tenant_id != project.tenant_id:
            return {"error": f"embedding reconcile {run_id} not found"}
        try:
            request_embedding_reconcile_cancel(session, run=run)
        except EmbeddingReconcileConflictError as exc:
            return {"error": str(exc)}
        records = tool._record_workspace_action(
            session,
            workspace,
            action="cancel_embedding_reconcile",
            target_locator=_ontology_definition_locator(
                definition_kind="embedding_reconcile_run",
                definition_id=run.id,
                name="entity_embeddings",
            ),
        )
        session.commit()
        session.refresh(run)
        payload = embedding_reconcile_payload(run)
    return provenance_marker(
        {"action": "cancel_embedding_reconcile", "run": payload},
        records=records,
    )


__all__ = [
    "cancel_embedding_reconcile",
    "list_embedding_reconcile_runs",
    "reconcile_entity_embeddings",
]
