"""Governed operation-type catalog exposed to the automation builder agent.

The builder composes governed actions by referencing an operation type's NAME
from an operational rule. Without the catalog of what already exists on
the project's operations model, the agent guesses names, falls back to
``agent_run`` nodes, or drops governed steps entirely. Surfacing the catalog in
the query result lets it map each governed action in the policy to a real
operation type -- and see when one is missing and must be created first.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import select

from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition


def load_available_operations(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """The project's governed operation types, for the builder to compose via
    an operational rule (which accepts the operation type's name)."""
    rows = list(
        session.exec(
            select(OntologyOperationTypeDefinition)
            .where(OntologyOperationTypeDefinition.project_id == project_id)
            .where(OntologyOperationTypeDefinition.tenant_id == tenant_id)
            .where(OntologyOperationTypeDefinition.status == "active")
            .order_by(OntologyOperationTypeDefinition.target_entity_type)
            .order_by(OntologyOperationTypeDefinition.name)
        ).all()
    )
    catalog: list[dict[str, Any]] = []
    for row in rows:
        policy = row.approval_policy or {}
        catalog.append(
            {
                "name": row.name,
                "display_name": row.display_name,
                "target_entity_type": row.target_entity_type,
                "allowed_source_states": list(row.allowed_source_states or []),
                "resulting_state": row.resulting_state,
                "requires_approval": bool(policy.get("requires_approval")),
                # Who may decide its runs beyond operation.run.approve, so the
                # builder can say (or set) who signs off on a governed step.
                "approver_roles": list(policy.get("approver_roles") or []),
                "allow_self_approval": policy.get("allow_self_approval") is not False,
                "review_agent_output": policy.get("review_agent_output") is True,
            }
        )
    return catalog
