"""CRUD for project-scoped relationship type definitions.

Mirrors the entity-type registry's CRUD shape. Property shape validation is
shared with the entity-type registry — same JSONB list of
``{name, type, ...}`` dicts.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
)
from backend.models.base import utcnow
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.entity_types import (
    DuplicateNameError,
    InvalidPropertyError,
    validate_properties,
)
from backend.modules.ontology.property_values.service import (
    ensure_property_definitions,
)
from backend.modules.ontology.relationship_types.inference_policy import (
    normalize_relationship_inference_policy,
)
from backend.modules.ontology.relationship_types.validation import (
    _validate_cardinality,
    _validate_name,
    validate_qualifier_discriminators,
    validate_type_side,
)
from backend.modules.project_branches.copy_on_write import (
    branch_kind_scope_clause,
    ensure_working_copy,
    record_working_copy_change,
    visible_row_for_kind,
)

logger = logging.getLogger(__name__)


def _ensure_branch_owned(
    session: Session,
    row: RelationshipTypeDefinition,
) -> RelationshipTypeDefinition:
    return ensure_working_copy(
        session,
        row,
        resource_kind="relationship_type",
        display_name=row.display_name,
    )


def create_relationship_type(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    name: str,
    display_name: str,
    from_entity_type: str,
    to_entity_type: str,
    cardinality: str,
    description: Optional[str] = None,
    properties: Optional[list[dict[str, Any]]] = None,
    predicate_aliases: Optional[list[str]] = None,
    qualifier_discriminators: Optional[list[str]] = None,
    inference_enabled: bool = False,
    inference_policy: Optional[dict[str, Any]] = None,
    created_by: Optional[uuid.UUID] = None,
    from_type_project_id: Optional[uuid.UUID] = None,
    to_type_project_id: Optional[uuid.UUID] = None,
    identifies_same_entity: bool = False,
) -> RelationshipTypeDefinition:
    """Create a new relationship type. Validates name format,
    cardinality, both entity-type references, and property shape
    before any write. Raises:

    - :class:`InvalidPropertyError` for bad name / property shape
    - :class:`UnknownCardinalityError` for an out-of-set cardinality
    - :class:`UnknownEntityTypeError` for an unresolved from/to ref
    - :class:`DuplicateNameError` on (project, name) collision
    """

    _validate_name(name)
    if project_id is None:
        raise ValueError("project_id is required for ontology relationship types")
    if identifies_same_entity and (
        from_type_project_id is not None
        or to_type_project_id in (None, project_id)
        or "*" in (from_entity_type, to_entity_type)
    ):
        raise InvalidPropertyError("Identity resolution needs concrete types in two projects.")
    existing = session.exec(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.project_id == project_id,
            RelationshipTypeDefinition.name == name,
            branch_kind_scope_clause(RelationshipTypeDefinition, resource_kind="relationship_type"),
        )
    ).first()
    if existing is not None:
        raise DuplicateNameError(f"relationship type name {name!r} already exists for this project")
    _validate_cardinality(cardinality)
    for type_name, side_project, label in (
        (from_entity_type, from_type_project_id, "from_entity_type"),
        (to_entity_type, to_type_project_id, "to_entity_type"),
    ):
        validate_type_side(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            foreign_project_id=side_project,
            type_name=type_name,
            field_label=label,
        )
    props = properties or []
    validate_properties(props)
    normalized_inference_policy = normalize_relationship_inference_policy(inference_policy)
    row = RelationshipTypeDefinition(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        name=name,
        display_name=display_name,
        description=description,
        from_entity_type=from_entity_type,
        to_entity_type=to_entity_type,
        from_type_project_id=from_type_project_id,
        to_type_project_id=to_type_project_id,
        identifies_same_entity=identifies_same_entity,
        cardinality=cardinality,
        properties=props,
        predicate_aliases=[str(a) for a in (predicate_aliases or [])],
        qualifier_discriminators=validate_qualifier_discriminators(
            qualifier_discriminators or [], props
        ),
        inference_enabled=bool(inference_enabled),
        inference_policy=normalized_inference_policy,
        created_by=created_by,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise DuplicateNameError(
            f"relationship type name {name!r} already exists for this project"
        ) from exc
    if current_project_branch_id() is not None:
        from backend.modules.project_branches.branches import record_branch_change

        record_branch_change(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            resource_kind="relationship_type",
            resource_id=row.id,
            display_name=row.display_name,
            details={
                "name": row.name,
                "from_entity_type": row.from_entity_type,
                "to_entity_type": row.to_entity_type,
            },
            actor_id=created_by,
            row_fingerprint=scoped_object_fingerprint(row),
        )
    # Inline property entries reference the project-level canonical property
    # vocabulary; create missing canonical definitions on first use.
    ensure_property_definitions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entries=props,
        created_by=created_by,
    )
    return row


def get_relationship_type(
    session: Session, type_id: uuid.UUID
) -> Optional[RelationshipTypeDefinition]:
    """Fetch by id. Returns ``None`` when not found."""
    return visible_row_for_kind(
        session, RelationshipTypeDefinition, type_id, resource_kind="relationship_type"
    )


def list_relationship_types(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    include_deprecated: bool = False,
) -> list[RelationshipTypeDefinition]:
    """List the project's relationship type registry, ordered by name."""
    if project_id is None:
        raise ValueError("project_id is required for ontology relationship types")
    stmt = select(RelationshipTypeDefinition)
    if tenant_id is None:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(RelationshipTypeDefinition.project_id) == project_id)
    stmt = stmt.where(
        branch_kind_scope_clause(RelationshipTypeDefinition, resource_kind="relationship_type")
    )
    if not include_deprecated:
        stmt = stmt.where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    stmt = stmt.order_by(col(RelationshipTypeDefinition.name))
    return list(session.scalars(stmt))


def update_relationship_type(
    session: Session,
    *,
    type_id: uuid.UUID,
    display_name: Optional[str] = None,
    description: Optional[str] = None,
    from_entity_type: Optional[str] = None,
    to_entity_type: Optional[str] = None,
    cardinality: Optional[str] = None,
    properties: Optional[list[dict[str, Any]]] = None,
    predicate_aliases: Optional[list[str]] = None,
    qualifier_discriminators: Optional[list[str]] = None,
    inference_enabled: Optional[bool] = None,
    inference_policy: Optional[dict[str, Any]] = None,
) -> Optional[RelationshipTypeDefinition]:
    """Partial update. ``None`` = "don't touch". Cannot rotate
    ``name`` / ``tenant_id`` / ``project_id`` (scope-immutable).

    Validates each new value before writing — a relationship
    that's already pointing at "person" can be re-pointed at
    "researcher" (a renamed type) only if "researcher" exists.
    """

    row = get_relationship_type(session, type_id)
    if row is None:
        return None
    row = _ensure_branch_owned(session, row)
    if display_name is not None:
        row.display_name = display_name
    if description is not None:
        row.description = description
    if row.identifies_same_entity and (
        (from_entity_type is not None and from_entity_type != row.from_entity_type)
        or (to_entity_type is not None and to_entity_type != row.to_entity_type)
    ):
        raise InvalidPropertyError("Create a new identity type to change its endpoints.")
    if from_entity_type is not None:
        validate_type_side(
            session,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            foreign_project_id=row.from_type_project_id,
            type_name=from_entity_type,
            field_label="from_entity_type",
        )
        row.from_entity_type = from_entity_type
    if to_entity_type is not None:
        validate_type_side(
            session,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            foreign_project_id=row.to_type_project_id,
            type_name=to_entity_type,
            field_label="to_entity_type",
        )
        row.to_entity_type = to_entity_type
    if cardinality is not None:
        _validate_cardinality(cardinality)
        row.cardinality = cardinality
    if properties is not None:
        validate_properties(properties)
    if properties is not None or qualifier_discriminators is not None:
        row.qualifier_discriminators = validate_qualifier_discriminators(
            row.qualifier_discriminators
            if qualifier_discriminators is None
            else qualifier_discriminators,
            row.properties if properties is None else properties,
        )
    if properties is not None:
        row.properties = properties
        ensure_property_definitions(
            session,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            entries=properties,
        )
    if inference_enabled is not None:
        row.inference_enabled = bool(inference_enabled)
    if inference_policy is not None:
        row.inference_policy = normalize_relationship_inference_policy(inference_policy)
    if predicate_aliases is not None:
        row.predicate_aliases = [str(a) for a in predicate_aliases]
    session.add(row)
    session.flush()
    _record_type_change(session, row, change_type="updated")
    return row


def deprecate_relationship_type(
    session: Session, type_id: uuid.UUID
) -> Optional[RelationshipTypeDefinition]:
    """Soft-deprecate. Existing relationships keep their
    type-string attribution; admin UIs hide deprecated types
    from pickers."""
    row = get_relationship_type(session, type_id)
    if row is None:
        return None
    row = _ensure_branch_owned(session, row)
    row.deprecated_at = utcnow()
    session.add(row)
    session.flush()
    _record_type_change(session, row, change_type="updated")
    return row


def undeprecate_relationship_type(
    session: Session, type_id: uuid.UUID
) -> Optional[RelationshipTypeDefinition]:
    row = get_relationship_type(session, type_id)
    if row is None:
        return None
    row = _ensure_branch_owned(session, row)
    row.deprecated_at = None
    session.add(row)
    session.flush()
    _record_type_change(session, row, change_type="updated")
    return row


def delete_relationship_type(session: Session, type_id: uuid.UUID) -> bool:
    """Hard delete. Returns True on success, False when not
    found."""
    row = get_relationship_type(session, type_id)
    if row is None:
        return False
    row = _ensure_branch_owned(session, row)
    if current_project_branch_id() is not None:
        record_working_copy_change(
            session,
            row,
            resource_kind="relationship_type",
            display_name=row.display_name,
            change_type="deleted",
            details={
                "name": row.name,
                "from_entity_type": row.from_entity_type,
                "to_entity_type": row.to_entity_type,
            },
        )
    session.delete(row)
    session.flush()
    return True


def _record_type_change(
    session: Session,
    row: RelationshipTypeDefinition,
    *,
    change_type: str,
) -> None:
    if current_project_branch_id() is None:
        return
    record_working_copy_change(
        session,
        row,
        resource_kind="relationship_type",
        display_name=row.display_name,
        change_type=change_type,
        details={
            "name": row.name,
            "from_entity_type": row.from_entity_type,
            "to_entity_type": row.to_entity_type,
        },
        row_fingerprint=scoped_object_fingerprint(row),
    )
