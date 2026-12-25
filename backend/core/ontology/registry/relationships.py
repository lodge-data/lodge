"""Relationship write operations for the ontology registry."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import text, tuple_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by
from backend.core.ontology.cross_project import require_declared_sides
from backend.core.ontology.registry.common import (
    assert_tenant_compatible,
    relationship_tenant_id,
    require_project_envelope,
    require_relationship_endpoint,
)
from backend.core.ontology.registry.reserved_properties import (
    reject_reserved_properties,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelope,
    projection_column_values,
)


def create_relationship(
    session: Session,
    project_id: uuid.UUID,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
    properties: dict | None = None,
    source_chunk_id: uuid.UUID | None = None,
    *,
    projection_envelope: ProjectionEnvelope | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    distinct_valid_from: bool = False,
    qualifier_discriminators: list[str] | None = None,
    new_relationship_id: uuid.UUID | None = None,
) -> EntityRelationship:
    """Create a relationship between two entities if it does not already exist.

    ``valid_from``/``valid_to`` bound the window in which the fact held in
    the world (NULL = unbounded). When the edge already exists and an
    interval is supplied, the stored bounds are updated -- callers asserting
    a dated fact are the authority for its window; interval-less calls never
    clear bounds someone else set.

    By default this is PAIR-replace (a caller supplying only
    valid_from sets valid_to=None), which suits row-shaped writers that
    state the whole window. Document extraction deliberately applies each
    side individually instead (see _stamp_edge_valid_time) because prose
    states partial windows; a tabular re-materialize over the same edge
    therefore wins over a document-derived bound. Observation streams that
    produce multiple closed intervals for the same pair set
    ``distinct_valid_from=True``. In that mode valid_from is part of the
    relationship identity, so replay updates one window while a later window
    remains a separate fact.
    ``qualifier_discriminators`` comes from the governed relationship type.
    It separates facts by qualifier values without asserting temporal bounds.
    """
    if distinct_valid_from and valid_from is None:
        raise ProjectionContractError("distinct temporal relationships require valid_from")
    reject_reserved_properties(properties)
    projection_envelope = require_project_envelope(projection_envelope, project_id)
    if from_entity_id == to_entity_id:
        raise ProjectionContractError("relationship endpoints must be distinct")
    from_entity = require_relationship_endpoint(session, from_entity_id, project_id, "source")
    to_entity = require_relationship_endpoint(session, to_entity_id, project_id, "target")
    require_declared_sides(
        session,
        project_id,
        relationship_type,
        from_project_id=from_entity.project_id,
        to_project_id=to_entity.project_id,
    )
    tenant_id = relationship_tenant_id(from_entity, to_entity, projection_envelope)
    scope_id = current_project_branch_id()
    if qualifier_discriminators:
        from backend.modules.ontology.relationship_core import relationship_identity_key

        def identity(values: dict | None) -> str:
            try:
                return relationship_identity_key(
                    type_name=relationship_type,
                    from_entity_id=from_entity_id,
                    to_entity_id=to_entity_id,
                    qualifiers=values,
                    qualifier_discriminators=qualifier_discriminators,
                )
            except (TypeError, ValueError) as exc:
                raise ProjectionContractError(
                    "Relationship identity qualifiers must be finite JSON values"
                ) from exc

        requested_identity = identity(properties)
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity_scope, 0))"),
            {
                "identity_scope": f"ontology:qualified-relationship:{tenant_id}:{project_id}:"
                f"{scope_id}:{from_entity_id}:{to_entity_id}:{relationship_type}"
            },
        )
    candidate_query = select(EntityRelationship).where(
        EntityRelationship.from_entity_id == from_entity_id,
        EntityRelationship.to_entity_id == to_entity_id,
        EntityRelationship.relationship_type == relationship_type,
        branch_scope_clause(EntityRelationship),
    )
    if distinct_valid_from:
        candidate_query = candidate_query.where(EntityRelationship.valid_from == valid_from)
    candidates = list(session.exec(candidate_query).all())
    if qualifier_discriminators:
        from backend.modules.ontology.record_rendering import render_relationship
        from backend.modules.permissions.data_access.operation_gate import require_operation

        admitted = []
        for row in candidates:
            # Identity cannot be compared against a hidden value as if absent.
            require_operation(
                session,
                project_id,
                AssetKind.RELATIONSHIP,
                row.id,
                "write",
                properties=qualifier_discriminators,
            )
            rendered = render_relationship(session, row)
            if rendered is not None and identity(rendered["properties"]) == requested_identity:
                admitted.append(row)
        candidates = admitted
    existing = _owned_candidate(candidates, scope_id)

    if existing is not None:
        return _reuse_existing(
            session,
            existing,
            project_id=project_id,
            tenant_id=tenant_id,
            scope_id=scope_id,
            envelope=projection_envelope,
            valid_from=valid_from,
            valid_to=valid_to,
        )

    rel = EntityRelationship(
        id=new_relationship_id or uuid.uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_type=relationship_type,
        properties=properties or {},
        source_chunk_id=source_chunk_id,
        valid_from=valid_from,
        valid_to=valid_to,
        # Ambient managed-pipeline test-run sandbox scope; NULL on live work.
        project_branch_id=current_project_branch_id(),
    )
    _insert_relationships(session, [rel], scope_id=scope_id, envelope=projection_envelope)
    return rel


def create_relationships(
    session: Session,
    project_id: uuid.UUID,
    pairs: Sequence[tuple[uuid.UUID, uuid.UUID]],
    relationship_type: str,
    properties: dict | None = None,
    *,
    projection_envelope: ProjectionEnvelope | None = None,
) -> list[EntityRelationship]:
    """:func:`create_relationship` for many ``(from, to)`` pairs of one type, in one pass.

    The same checks and the same reuse of an existing link as the single
    call, with one lookup for every pair's existing link and one flush for the
    new ones, so linking a run to hundreds of records costs a handful of
    statements rather than several per link. For links without qualifier
    identity or validity windows, which take the single call. Returns one
    relationship per pair, in pair order; a repeated pair names the same link.
    """
    reject_reserved_properties(properties)
    projection_envelope = require_project_envelope(projection_envelope, project_id)
    if any(from_id == to_id for from_id, to_id in pairs):
        raise ProjectionContractError("relationship endpoints must be distinct")
    if not pairs:
        return []
    sources, targets = _require_endpoints(session, project_id, pairs)
    for from_project_id, to_project_id in {
        (sources[from_id].project_id, targets[to_id].project_id) for from_id, to_id in pairs
    }:
        require_declared_sides(
            session,
            project_id,
            relationship_type,
            from_project_id=from_project_id,
            to_project_id=to_project_id,
        )
    scope_id = current_project_branch_id()
    candidates: dict[tuple[uuid.UUID, uuid.UUID], list[EntityRelationship]] = {}
    for row in session.exec(
        select(EntityRelationship).where(
            tuple_(
                col(EntityRelationship.from_entity_id), col(EntityRelationship.to_entity_id)
            ).in_(list(dict.fromkeys(pairs))),
            EntityRelationship.relationship_type == relationship_type,
            branch_scope_clause(EntityRelationship),
        )
    ).all():
        candidates.setdefault((row.from_entity_id, row.to_entity_id), []).append(row)

    by_pair: dict[tuple[uuid.UUID, uuid.UUID], EntityRelationship] = {}
    new_rows: list[EntityRelationship] = []
    for from_id, to_id in dict.fromkeys(pairs):
        tenant_id = relationship_tenant_id(sources[from_id], targets[to_id], projection_envelope)
        existing = _owned_candidate(candidates.get((from_id, to_id), []), scope_id)
        if existing is not None:
            by_pair[(from_id, to_id)] = _reuse_existing(
                session,
                existing,
                project_id=project_id,
                tenant_id=tenant_id,
                scope_id=scope_id,
                envelope=projection_envelope,
            )
            continue
        rel = EntityRelationship(
            project_id=project_id,
            tenant_id=tenant_id,
            from_entity_id=from_id,
            to_entity_id=to_id,
            relationship_type=relationship_type,
            properties=dict(properties or {}),
            project_branch_id=scope_id,
        )
        new_rows.append(rel)
        by_pair[(from_id, to_id)] = rel
    _insert_relationships(session, new_rows, scope_id=scope_id, envelope=projection_envelope)
    return [by_pair[pair] for pair in pairs]


def _require_endpoints(
    session: Session,
    project_id: uuid.UUID,
    pairs: Sequence[tuple[uuid.UUID, uuid.UUID]],
) -> tuple[dict[uuid.UUID, Entity], dict[uuid.UUID, Entity]]:
    """Every source and target, checked as the single call checks its two, read in one query."""
    endpoint_ids = {entity_id for pair in pairs for entity_id in pair}
    # Held while the checks run: their ``session.get`` finds these rows in the
    # identity map, which keeps clean rows only weakly.
    _loaded = session.exec(select(Entity).where(col(Entity.id).in_(endpoint_ids))).all()

    def checked(ids, role: str) -> dict[uuid.UUID, Entity]:
        return {
            entity_id: require_relationship_endpoint(session, entity_id, project_id, role)
            for entity_id in dict.fromkeys(ids)
        }

    return (
        checked((from_id for from_id, _ in pairs), "source"),
        checked((to_id for _, to_id in pairs), "target"),
    )


def _owned_candidate(
    candidates: list[EntityRelationship], scope_id: uuid.UUID | None
) -> EntityRelationship | None:
    """The link this scope writes through: its own copy first, else Main's."""
    return next(
        (row for row in candidates if is_owned_by(row, scope_id)),
        next((row for row in candidates if is_main_owned(row)), None),
    )


def _reuse_existing(
    session: Session,
    existing: EntityRelationship,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    scope_id: uuid.UUID | None,
    envelope: ProjectionEnvelope,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
) -> EntityRelationship:
    """Re-assert an existing link: stamp this write on it rather than insert a duplicate."""
    if existing.project_id != project_id:
        raise ProjectionContractError(
            "existing relationship project_id does not match ontology write project_id"
        )
    assert_tenant_compatible(existing.tenant_id, envelope)
    if scope_id is not None and is_main_owned(existing):
        # Re-asserting a Main fact on a branch edits the branch's working
        # copy of that same logical relationship. A fresh insert would show
        # the edge twice on the branch and promote a duplicate on merge.
        from backend.modules.ontology.operations.object_state import (
            ensure_branch_relationship,
        )

        existing = ensure_branch_relationship(session, existing)
    if existing.tenant_id is None:
        existing.tenant_id = tenant_id
    if (valid_from, valid_to) != (None, None) and (
        existing.valid_from,
        existing.valid_to,
    ) != (valid_from, valid_to):
        existing.valid_from = valid_from
        existing.valid_to = valid_to
    output_locator = {"relationship_id": str(existing.id)}
    for key, value in projection_column_values(
        envelope,
        output_locator=output_locator,
    ).items():
        setattr(existing, key, value)
    session.add(existing)
    return existing


def _insert_relationships(
    session: Session,
    rows: list[EntityRelationship],
    *,
    scope_id: uuid.UUID | None,
    envelope: ProjectionEnvelope,
) -> None:
    """Insert new links with their branch change records, projection stamps and typed values."""
    for rel in rows:
        # Ids are assigned on construction, so the stamp rides in the INSERT.
        output_locator = {"relationship_id": str(rel.id)}
        for key, value in projection_column_values(
            envelope,
            output_locator=output_locator,
        ).items():
            setattr(rel, key, value)
    session.add_all(rows)
    session.flush()
    if scope_id is not None:
        from backend.modules.project_branches.branches import record_branch_change

        for rel in rows:
            record_branch_change(
                session,
                project_id=rel.project_id,
                tenant_id=rel.tenant_id,
                resource_kind="relationship",
                resource_id=rel.id,
                display_name=rel.relationship_type,
                details={
                    "from_entity_id": rel.from_entity_id,
                    "to_entity_id": rel.to_entity_id,
                    "relationship_type": rel.relationship_type,
                },
            )
        session.flush()
    with_properties = [rel for rel in rows if rel.properties]
    if with_properties:
        # Keep the typed filter index derived from the JSONB display model.
        # Deferred import: backend.core must not import backend.modules at
        # module import time.
        from backend.modules.ontology.property_values.service import (
            sync_relationship_property_values,
        )

        for rel in with_properties:
            sync_relationship_property_values(session, rel)
