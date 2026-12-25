"""Compatibility cleanup for callers that still provide in-memory active keys."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any, TypeVar, cast

from sqlalchemy import delete
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.core.ontology.branch_visibility import namespace_owned_clause
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.relationship_contributions.branch_cleanup import (
    record_branch_relationship_deletions,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_assertion_id,
    tabular_mapping_id_for_relationship_scope,
)

RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE = "active"
_RELATIONSHIP_CLEANUP_CHUNK_SIZE = 5000
_T = TypeVar("_T")


def delete_stale_relationship_contributions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projector_id: str,
    write_scope: str,
    active_contribution_keys: Iterable[str],
    active_tabular_assertion_ids: Iterable[uuid.UUID] = (),
) -> tuple[int, int]:
    """Delete stale contributions for an in-memory active-key collection."""

    active_keys = {str(key) for key in active_contribution_keys}
    stmt = (
        select(
            OntologyRelationshipContribution.id,
            OntologyRelationshipContribution.relationship_id,
            OntologyRelationshipContribution.contribution_key,
        )
        .where(col(OntologyRelationshipContribution.project_id) == project_id)
        .where(col(OntologyRelationshipContribution.projector_id) == projector_id)
        .where(col(OntologyRelationshipContribution.write_scope) == write_scope)
        .where(exact_branch_scope_clause(OntologyRelationshipContribution))
    )
    stmt = _tenant_filter(stmt, OntologyRelationshipContribution, tenant_id)
    stale_ids: set[uuid.UUID] = set()
    stale_compact_ids: set[tuple[uuid.UUID, uuid.UUID]] = set()
    relationship_ids: set[uuid.UUID] = set()
    for contribution_id, relationship_id, contribution_key in session.execute(stmt).all():
        if contribution_key in active_keys:
            continue
        if contribution_id is not None:
            stale_ids.add(contribution_id)
        if relationship_id is not None:
            relationship_ids.add(relationship_id)
    mapping_id = tabular_mapping_id_for_relationship_scope(projector_id, write_scope)
    if mapping_id is not None:
        compact_stmt = (
            select(
                TabularRelationshipAssertion.branch_scope_id,
                TabularRelationshipAssertion.assertion_id,
                TabularRelationshipAssertion.relationship_id,
            )
            .join(
                EntityTabularContribution,
                col(EntityTabularContribution.id)
                == TabularRelationshipAssertion.entity_tabular_contribution_id,
            )
            .where(col(EntityTabularContribution.project_id) == project_id)
            .where(col(EntityTabularContribution.mapping_id) == mapping_id)
            .where(
                namespace_owned_clause(
                    TabularRelationshipAssertion.branch_scope_id, current_project_branch_id()
                )
            )
        )
        compact_stmt = _tenant_filter(compact_stmt, EntityTabularContribution, tenant_id)
        active_assertion_ids = {
            *active_tabular_assertion_ids,
            *(tabular_assertion_id(key) for key in active_keys),
        }
        for scope_id, assertion_id, relationship_id in session.execute(compact_stmt):
            if assertion_id in active_assertion_ids:
                continue
            stale_compact_ids.add((scope_id, assertion_id))
            relationship_ids.add(relationship_id)
    if not stale_ids and not stale_compact_ids:
        return 0, 0

    relationship_ids_with_other_contributions: set[uuid.UUID] = set()
    for chunk in _chunks(relationship_ids, _RELATIONSHIP_CLEANUP_CHUNK_SIZE):
        other_stmt = (
            select(
                OntologyRelationshipContribution.id,
                OntologyRelationshipContribution.relationship_id,
            )
            .where(col(OntologyRelationshipContribution.project_id) == project_id)
            .where(col(OntologyRelationshipContribution.relationship_id).in_(chunk))
            .where(
                col(OntologyRelationshipContribution.status)
                == RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE
            )
            .where(exact_branch_scope_clause(OntologyRelationshipContribution))
        )
        other_stmt = _tenant_filter(other_stmt, OntologyRelationshipContribution, tenant_id)
        for contribution_id, relationship_id in session.execute(other_stmt).all():
            if contribution_id not in stale_ids and relationship_id is not None:
                relationship_ids_with_other_contributions.add(relationship_id)
        compact_support_stmt = (
            select(
                TabularRelationshipAssertion.branch_scope_id,
                TabularRelationshipAssertion.assertion_id,
                TabularRelationshipAssertion.relationship_id,
            )
            .join(
                EntityTabularContribution,
                col(EntityTabularContribution.id)
                == TabularRelationshipAssertion.entity_tabular_contribution_id,
            )
            .where(col(EntityTabularContribution.project_id) == project_id)
            .where(col(TabularRelationshipAssertion.relationship_id).in_(chunk))
            .where(
                namespace_owned_clause(
                    TabularRelationshipAssertion.branch_scope_id, current_project_branch_id()
                )
            )
        )
        compact_support_stmt = _tenant_filter(
            compact_support_stmt, EntityTabularContribution, tenant_id
        )
        for scope_id, assertion_id, relationship_id in session.execute(compact_support_stmt):
            if (scope_id, assertion_id) not in stale_compact_ids:
                relationship_ids_with_other_contributions.add(relationship_id)

    relationship_ids_to_delete = relationship_ids - relationship_ids_with_other_contributions
    record_branch_relationship_deletions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        relationship_ids=relationship_ids_to_delete,
    )
    for chunk in _chunks(stale_ids, _RELATIONSHIP_CLEANUP_CHUNK_SIZE):
        delete_stmt = delete(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.id).in_(chunk),
            exact_branch_scope_clause(OntologyRelationshipContribution),
        )
        session.execute(_tenant_filter(delete_stmt, OntologyRelationshipContribution, tenant_id))
    for compact_chunk in _chunks(stale_compact_ids, _RELATIONSHIP_CLEANUP_CHUNK_SIZE):
        for scope_id, assertion_id in compact_chunk:
            session.execute(
                delete(TabularRelationshipAssertion).where(
                    col(TabularRelationshipAssertion.branch_scope_id) == scope_id,
                    col(TabularRelationshipAssertion.assertion_id) == assertion_id,
                )
            )
    session.flush()

    deleted_relationships = 0
    from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
        materialization_input_write,
    )

    for chunk in _chunks(relationship_ids_to_delete, _RELATIONSHIP_CLEANUP_CHUNK_SIZE):
        relationship_delete = delete(EntityRelationship).where(
            col(EntityRelationship.project_id) == project_id,
            col(EntityRelationship.id).in_(chunk),
            exact_branch_scope_clause(EntityRelationship),
        )
        with materialization_input_write(session, "relationship", chunk):
            result = session.execute(
                _tenant_filter(relationship_delete, EntityRelationship, tenant_id)
            )
        deleted_relationships += cast(Any, result).rowcount or 0
    if relationship_ids_to_delete:
        session.flush()
    return len(stale_ids) + len(stale_compact_ids), deleted_relationships


def _chunks(values: Iterable[_T], size: int) -> Iterable[list[_T]]:
    batch: list[_T] = []
    for value in values:
        batch.append(value)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _tenant_filter(stmt, model, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


__all__ = ["delete_stale_relationship_contributions"]
