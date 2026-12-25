"""Database helpers for semantic fact-lift projection."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TypeVar

from sqlalchemy import text, tuple_
from sqlmodel import Session, col, select

from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    semantic_fact_lift_projector_id,
    semantic_fact_lift_write_scope,
)
from backend.modules.ontology.relationship_contributions.service import (
    delete_stale_relationship_contributions,
)
from backend.modules.ontology.semantic_fact_lift.contracts import (
    ROLE_DIRECTION_OUTGOING,
    SemanticFactLiftSpec,
)
from backend.modules.ontology.semantic_fact_lift.summary import LiftCandidate
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    TabularRelationshipRef,
)

CHUNK_SIZE = 5000
_T = TypeVar("_T")


@dataclass(frozen=True)
class RoleEndpoint:
    entity_id: uuid.UUID
    relationship_id: uuid.UUID


def load_fact_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    fact_entity_ids: set[uuid.UUID],
    fact_entity_type: str,
) -> dict[uuid.UUID, Entity]:
    if not fact_entity_ids:
        return {}
    rows: dict[uuid.UUID, Entity] = {}
    for chunk in chunks(list(fact_entity_ids), CHUNK_SIZE):
        stmt = (
            select(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.id).in_(chunk))
            .where(col(Entity.entity_type) == fact_entity_type)
            .where(col(Entity.archived_at).is_(None))
        )
        stmt = _tenant_filter(stmt, Entity, tenant_id)
        for entity in session.scalars(stmt).all():
            rows[entity.id] = entity
    return rows


def load_role_endpoints(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    fact_ids: list[uuid.UUID],
    spec: SemanticFactLiftSpec,
) -> dict[str, dict[uuid.UUID, list[RoleEndpoint]]]:
    role_endpoints: dict[str, dict[uuid.UUID, list[RoleEndpoint]]] = {}
    if not fact_ids:
        return role_endpoints
    for role in spec.endpoint_roles.values():
        stmt = (
            select(
                EntityRelationship.id,
                EntityRelationship.from_entity_id,
                EntityRelationship.to_entity_id,
            )
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.relationship_type) == role.relationship_type)
        )
        if role.direction == ROLE_DIRECTION_OUTGOING:
            stmt = stmt.where(col(EntityRelationship.from_entity_id).in_(fact_ids))
        else:
            stmt = stmt.where(col(EntityRelationship.to_entity_id).in_(fact_ids))
        stmt = _tenant_filter(stmt, EntityRelationship, tenant_id)
        by_fact: dict[uuid.UUID, list[RoleEndpoint]] = {}
        for relationship_id, from_entity_id, to_entity_id in session.execute(stmt).all():
            fact_id = from_entity_id if role.direction == ROLE_DIRECTION_OUTGOING else to_entity_id
            endpoint_id = (
                to_entity_id if role.direction == ROLE_DIRECTION_OUTGOING else from_entity_id
            )
            by_fact.setdefault(fact_id, []).append(
                RoleEndpoint(entity_id=endpoint_id, relationship_id=relationship_id)
            )
        role_endpoints[role.name] = by_fact
    return role_endpoints


def load_endpoint_tenant_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    endpoint_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID | None]:
    endpoint_tenant_ids: dict[uuid.UUID, uuid.UUID | None] = {}
    for chunk in chunks(list(endpoint_ids), CHUNK_SIZE):
        stmt = (
            select(Entity.id, Entity.tenant_id)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.id).in_(chunk))
            .where(col(Entity.archived_at).is_(None))
        )
        stmt = _tenant_filter(stmt, Entity, tenant_id)
        for endpoint_id, endpoint_tenant_id in session.execute(stmt).all():
            endpoint_tenant_ids[endpoint_id] = endpoint_tenant_id
    return endpoint_tenant_ids


def preload_relationship_cache(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_keys: set[tuple[uuid.UUID, uuid.UUID, str]],
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
) -> None:
    missing = [key for key in relationship_keys if key not in relationship_cache]
    if not missing:
        return
    if session.get_bind().dialect.name == "postgresql":
        _preload_relationship_cache_with_key_table(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            relationship_keys=missing,
            relationship_cache=relationship_cache,
        )
        return
    for key_chunk in chunks(missing, CHUNK_SIZE):
        stmt = (
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(
                tuple_(
                    col(EntityRelationship.from_entity_id),
                    col(EntityRelationship.to_entity_id),
                    col(EntityRelationship.relationship_type),
                ).in_(key_chunk)
            )
        )
        stmt = _tenant_filter(stmt, EntityRelationship, tenant_id)
        for relationship in session.scalars(stmt).all():
            relationship_cache[
                (
                    relationship.from_entity_id,
                    relationship.to_entity_id,
                    relationship.relationship_type,
                )
            ] = relationship


def _preload_relationship_cache_with_key_table(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_keys: list[tuple[uuid.UUID, uuid.UUID, str]],
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
) -> None:
    table_name = f"tmp_sfl_relationship_keys_{uuid.uuid4().hex}"
    session.execute(
        text(
            f"""
            CREATE TEMPORARY TABLE {table_name} (
                from_entity_id UUID NOT NULL,
                to_entity_id UUID NOT NULL,
                relationship_type TEXT NOT NULL,
                PRIMARY KEY (from_entity_id, to_entity_id, relationship_type)
            ) ON COMMIT DROP
            """
        )
    )
    copy_insert_text_rows(
        session,
        table_name=table_name,
        column_names=["from_entity_id", "to_entity_id", "relationship_type"],
        rows=relationship_keys,
    )
    relationship_ids = [
        relationship_id
        for (relationship_id,) in session.execute(
            text(
                f"""
                SELECT relationship.id
                FROM entity_relationships relationship
                JOIN {table_name} candidate
                  ON candidate.from_entity_id = relationship.from_entity_id
                 AND candidate.to_entity_id = relationship.to_entity_id
                 AND candidate.relationship_type = relationship.relationship_type
                WHERE relationship.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND relationship.tenant_id IS NULL)
                    OR relationship.tenant_id = :tenant_id
                  )
                """
            ),
            {"project_id": project_id, "tenant_id": tenant_id},
        ).all()
    ]
    if not relationship_ids:
        return
    for relationship_id_chunk in chunks(relationship_ids, CHUNK_SIZE):
        stmt = (
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.id).in_(relationship_id_chunk))
        )
        stmt = _tenant_filter(stmt, EntityRelationship, tenant_id)
        for relationship in session.scalars(stmt).all():
            relationship_cache[
                (
                    relationship.from_entity_id,
                    relationship.to_entity_id,
                    relationship.relationship_type,
                )
            ] = relationship


def preload_existing_relationship_cache_for_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    candidates: list[LiftCandidate],
    relationship_types_with_edges: set[str],
    run_relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
) -> dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef]:
    relationship_keys = {
        (candidate.from_entity_id, candidate.to_entity_id, candidate.relationship_type)
        for candidate in candidates
    }
    preload_keys = {
        relationship_key
        for relationship_key in relationship_keys
        if relationship_key[2] in relationship_types_with_edges
        and relationship_key not in run_relationship_cache
    }
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef] = {}
    if preload_keys:
        preload_relationship_cache(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            relationship_keys=preload_keys,
            relationship_cache=relationship_cache,
        )
        run_relationship_cache.update(relationship_cache)
    return relationship_cache


def relationship_types_with_existing_edges(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_types: set[str],
) -> set[str]:
    if not relationship_types:
        return set()
    stmt = (
        select(EntityRelationship.relationship_type)
        .where(col(EntityRelationship.project_id) == project_id)
        .where(col(EntityRelationship.relationship_type).in_(relationship_types))
        .distinct()
    )
    stmt = _tenant_filter(stmt, EntityRelationship, tenant_id)
    return {relationship_type for (relationship_type,) in session.execute(stmt).all()}


def cleanup_removed_mapping_scopes(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    mapping_id: uuid.UUID,
    active_scope_pairs: set[tuple[str, str]],
) -> tuple[int, int, int]:
    prefix = f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:{mapping_id}:"
    stmt = (
        select(
            OntologyRelationshipContribution.projector_id,
            OntologyRelationshipContribution.write_scope,
        )
        .where(col(OntologyRelationshipContribution.project_id) == project_id)
        .where(col(OntologyRelationshipContribution.projector_id).like(f"{prefix}%"))
        .distinct()
    )
    stmt = _tenant_filter(stmt, OntologyRelationshipContribution, tenant_id)
    cleaned = deleted_contributions = deleted_edges = 0
    for projector_id, write_scope in session.execute(stmt).all():
        if not projector_id or not write_scope or (projector_id, write_scope) in active_scope_pairs:
            continue
        contribution_count, edge_count = delete_stale_relationship_contributions(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            projector_id=projector_id,
            write_scope=write_scope,
            active_contribution_keys=(),
        )
        cleaned += 1
        deleted_contributions += contribution_count
        deleted_edges += edge_count
    return cleaned, deleted_contributions, deleted_edges


def envelope_for_spec(
    base_envelope: ProjectionEnvelope,
    mapping_id: uuid.UUID,
    lift_key: str,
) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=base_envelope.run_id,
        project_id=base_envelope.project_id,
        tenant_id=base_envelope.tenant_id,
        project_branch_id=base_envelope.project_branch_id,
        source=base_envelope.source,
        projector_id=semantic_fact_lift_projector_id(mapping_id, lift_key),
        write_scope=semantic_fact_lift_write_scope(mapping_id, lift_key),
        actor_id=base_envelope.actor_id,
        confidence=base_envelope.confidence,
        review_status=base_envelope.review_status,
    )


def chunks(values: list[_T], size: int) -> Iterable[list[_T]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def unique_chunks(values: Iterable[_T], size: int) -> list[list[_T]]:
    seen: set[_T] = set()
    result: list[list[_T]] = []
    chunk: list[_T] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        chunk.append(value)
        if len(chunk) >= size:
            result.append(chunk)
            chunk = []
    if chunk:
        result.append(chunk)
    return result


__all__ = [
    "CHUNK_SIZE",
    "RoleEndpoint",
    "chunks",
    "cleanup_removed_mapping_scopes",
    "envelope_for_spec",
    "load_endpoint_tenant_ids",
    "load_fact_entities",
    "load_role_endpoints",
    "preload_existing_relationship_cache_for_candidates",
    "preload_relationship_cache",
    "relationship_types_with_existing_edges",
    "unique_chunks",
]
