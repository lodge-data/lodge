"""Alias learning: an operator's bind decision teaches the vocabulary.

When an operator binds a raw surface to a canonical type/predicate, the
surface becomes an alias on the target definition, so the NEXT extraction
binds it automatically (exact alias match at 0.96/0.92 - no embedding call,
no re-triage). The doctrine holds: the resolver proposes, only an operator
action writes aliases - this module runs inside the operator's bind
transaction and nowhere else.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.vocabulary_resolution.service import normalize_surface

# Kinds whose surface IS a predicate: aliases land on the relationship type.
_PREDICATE_KINDS = {
    "relationship_type",
    "relation_parse_failure",
    "relation_predicate_unresolved",
}
# Kinds whose surface IS an entity-type name.
_ENTITY_TYPE_KINDS = {"entity_type"}


def learn_alias_for_bind(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    observation_kind: str,
    surface: str,
    canonical_name: str,
) -> bool:
    """Append the bound surface to the canonical target's aliases.

    Returns True when an alias was written. No-ops for kinds whose surface is
    not the thing that failed to bind (record parse failures, endpoint-unbound
    relations), when the surface already matches the target name or an
    existing alias (normalized comparison - the resolver compares normalized),
    or when the canonical target does not exist.
    """

    normalized_surface = normalize_surface(surface)
    if not normalized_surface:
        return False

    if observation_kind in _ENTITY_TYPE_KINDS:
        row = _target_row(
            session, EntityTypeDefinition, tenant_id=tenant_id, project_id=project_id,
            name=canonical_name,
        )
        if row is None or normalized_surface == normalize_surface(row.name):
            return False
        existing = [str(alias) for alias in (row.type_aliases or [])]
        if any(normalize_surface(alias) == normalized_surface for alias in existing):
            return False
        row.type_aliases = [*existing, normalized_surface]
        session.add(row)
        return True

    if observation_kind in _PREDICATE_KINDS:
        row = _target_row(
            session, RelationshipTypeDefinition, tenant_id=tenant_id, project_id=project_id,
            name=canonical_name,
        )
        if row is None or normalized_surface == normalize_surface(row.name):
            return False
        existing = [str(alias) for alias in (row.predicate_aliases or [])]
        if any(normalize_surface(alias) == normalized_surface for alias in existing):
            return False
        row.predicate_aliases = [*existing, normalized_surface]
        session.add(row)
        return True

    return False


def canonical_target_exists(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    observation_kind: str,
    canonical_name: str,
) -> bool:
    """Whether the bind target names a real definition (guards the endpoint)."""

    model = (
        RelationshipTypeDefinition
        if observation_kind in _PREDICATE_KINDS
        else EntityTypeDefinition
    )
    return (
        _target_row(
            session, model, tenant_id=tenant_id, project_id=project_id, name=canonical_name
        )
        is not None
    )


def _target_row(session: Session, model, *, tenant_id, project_id, name):
    stmt = select(model).where(
        col(model.project_id) == project_id,
        col(model.name) == name,
    )
    if tenant_id is None:
        stmt = stmt.where(col(model.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(model.tenant_id) == tenant_id)
    return session.exec(stmt).first()


__all__ = ["canonical_target_exists", "learn_alias_for_bind"]
