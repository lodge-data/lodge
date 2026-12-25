"""Resolve operation type definitions that share an asset kind with operation runs."""

from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition


def branch_operation_type_exists(
    session: Session,
    *,
    branch_id: uuid.UUID,
    resource_id: uuid.UUID,
) -> bool:
    return (
        session.exec(
            select(OntologyOperationTypeDefinition.id)
            .where(
                OntologyOperationTypeDefinition.id == resource_id,
                OntologyOperationTypeDefinition.project_branch_id == branch_id,
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        is not None
    )


def main_operation_type_exists(session: Session, *, resource_id: uuid.UUID) -> bool:
    return (
        session.exec(
            select(OntologyOperationTypeDefinition.id)
            .where(
                OntologyOperationTypeDefinition.id == resource_id,
                main_owned_clause(OntologyOperationTypeDefinition),
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        is not None
    )


__all__ = ["branch_operation_type_exists", "main_operation_type_exists"]
