"""Admin API for reviewed contract-backed entity-resolution decisions."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.modules.ontology.identity_resolution import (
    IdentityResolutionError,
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.ontology.resolution import (
    InvalidResolutionDecisionError,
)


def _activate_decision_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    decision_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    label: str,
    decision_ids: list[uuid.UUID] | None = None,
) -> None:
    try:
        revision = create_entity_graph_revision(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            source_kind="entity_resolution_decision",
            source_run_id=None,
            source_decision_id=decision_id,
            source_decision_ids=decision_ids,
            actor_id=actor_id,
            label=label,
        )
    except IdentityResolutionError as exc:
        raise InvalidResolutionDecisionError(
            f"entity graph revision could not be compiled: {exc}"
        ) from exc
    try:
        activate_entity_graph_revision(
            session,
            revision_id=revision.id,
            tenant_id=tenant_id,
            actor_id=actor_id,
        )
    except IdentityResolutionError as exc:
        revision.metadata_json = {
            **dict(revision.metadata_json or {}),
            "activation_status": "skipped",
            "activation_error": str(exc),
            "activation_error_kind": exc.__class__.__name__,
        }
        session.add(revision)
        session.flush()
