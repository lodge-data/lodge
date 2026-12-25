"""Ontology change migration with backfill.

Project ontology types ship with stable string identifiers
(``EntityTypeDefinition.name``, ``RelationshipTypeDefinition.name``,
the property ``name`` keys inside ``EntityTypeDefinition.properties``).
Once those identifiers are referenced from live data, renaming
them is destructive — every entity, relationship, and rule that
points at the old name silently goes orphan.

This module ships the rename-with-backfill workflow.
``rename_entity_type`` updates the type definition AND every
dependent row in the same transaction:

  - ``entity_type_definitions.name``       (the rename itself)
  - ``entities.entity_type``               (live entities)
  - ``relationship_type_definitions.from_entity_type`` and
    ``.to_entity_type``                    (relationship endpoints)
  - ``entity_resolution_contracts.entity_type_name``
  - ``ontology_schemas.entity_types[*].name``     (project-local
    JSONB entries)

``rename_relationship_type`` does the parallel set for relationship
references:

  - ``relationship_type_definitions.name``
  - ``entity_relationships.relationship_type``
  - ``ontology_schemas.relationship_types[*].name``

``rename_entity_type_property`` rewrites a single property name
inside one entity type's ``properties`` JSONB, AND walks
``entities.properties`` for every live entity tagged with that
type to migrate matching JSONB keys.

Atomicity: every operation runs inside the caller's session and
flushes incrementally. Callers (the endpoint) commit at the end;
on any failure they roll back, leaving ALL referenced tables
unchanged. There is no in-flight inconsistency window where the
type row has the new name but dependent rows still carry the
old one.

Idempotence: renaming to the same name is a no-op. Returns a
``RenameReport`` with zeroed counts so admin UIs can
distinguish "nothing to do" from "rename succeeded".

Out of scope (these are separate features if researchers ask for them):
  - Cross-tenant rename (the rename is tenant-local; cross-tenant
    type unification is its own design).
  - "Soft rename" via deprecate-and-create (the operator can
    achieve that via existing :func:`deprecate_type_definition`
    + :func:`create_type_definition`; it's deliberately kept out
    of this module because the destructive backfill path is the
    one that needs the most care).
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.modules.ontology.migration.common import (
    _ENTITY_PROPERTY_RENAME_CAP,
    EntityCountTooLargeError,
    InvalidNameError,
    NameCollisionError,
    PropertyNotFoundError,
    RenameReport,
    TypeNotFoundError,
    _get_entity_type_or_404,
    _get_relationship_type_or_404,
    _scoped,
    _validate_name,
)
from backend.modules.ontology.migration.project_schemas import (
    _rewrite_project_schemas_entity_type,
    _rewrite_project_schemas_relationship_type,
)
from backend.modules.ontology.migration.properties import (
    rename_entity_type_property as _rename_entity_type_property,
)

# ---------------------------------------------------------------------------
# rename_entity_type
# ---------------------------------------------------------------------------


def rename_entity_type(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    old_name: str,
    new_name: str,
) -> RenameReport:
    """Rename an entity type and backfill every dependent row.

    Validates ``new_name``, looks up the source row in the
    caller's tenant (404 on miss), checks for collision against
    any existing type with the destination name (409), updates
    the row, then backfills:

      - ``entities.entity_type``
      - ``relationship_type_definitions.from_entity_type`` /
        ``to_entity_type`` (one row may match both endpoints)
      - ``entity_resolution_contracts.entity_type_name``
      - ``ontology_schemas.entity_types[*].name`` for the current
        project (in-Python JSONB rewrite — small N at expected
        volumes; admin UI is project-by-project anyway)

    Idempotent: ``old_name == new_name`` short-circuits to an
    all-zero report.
    """
    _validate_name("old_name", old_name)
    _validate_name("new_name", new_name)
    source = _get_entity_type_or_404(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=old_name,
    )
    if old_name == new_name:
        # Nothing to do, but the source row still exists. Return
        # an empty report so the caller can distinguish "no-op"
        # from "missing".
        return RenameReport()

    # Detect collision BEFORE the rename. A SQL unique constraint
    # would also catch this on flush, but checking here gives a
    # cleaner error path with the standard 409 message.
    collision = select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == new_name)
    collision = _scoped(collision, tenant_id, EntityTypeDefinition.tenant_id)
    collision = collision.where(col(EntityTypeDefinition.project_id) == project_id)
    if session.scalar(collision) is not None:
        raise NameCollisionError(f"entity type {new_name!r} already exists in this tenant")

    # Rename the canonical row.
    source.name = new_name
    session.add(source)
    try:
        session.flush()
    except IntegrityError as exc:
        # Belt + suspenders: collision pre-check should already
        # have caught this. The narrow race window is a concurrent
        # writer winning between our pre-check and this flush.
        # We re-raise as NameCollisionError but DO NOT rollback —
        # the caller (endpoint) owns the session lifecycle and
        # will roll back when handling the typed exception.
        raise NameCollisionError(f"entity type {new_name!r} already exists in this tenant") from exc

    report_entities = session.execute(
        _scoped(
            update(Entity).where(col(Entity.entity_type) == old_name).values(entity_type=new_name),
            tenant_id,
            Entity.tenant_id,
        ).where(col(Entity.project_id) == project_id)
    ).rowcount  # type: ignore[attr-defined]

    # Relationship endpoint backfill: a single row can match both
    # ``from_entity_type`` AND ``to_entity_type`` (a self-loop
    # like person → person), so two UPDATEs are correct + the
    # endpoint counter sums both. Unique-constraint shape on
    # the relationship_type_definitions table doesn't include
    # from/to columns, so this can't IntegrityError on rename.
    rels_from = session.execute(
        _scoped(
            update(RelationshipTypeDefinition)
            .where(col(RelationshipTypeDefinition.from_entity_type) == old_name)
            .values(from_entity_type=new_name),
            tenant_id,
            RelationshipTypeDefinition.tenant_id,
        ).where(col(RelationshipTypeDefinition.project_id) == project_id)
    ).rowcount  # type: ignore[attr-defined]
    rels_to = session.execute(
        _scoped(
            update(RelationshipTypeDefinition)
            .where(col(RelationshipTypeDefinition.to_entity_type) == old_name)
            .values(to_entity_type=new_name),
            tenant_id,
            RelationshipTypeDefinition.tenant_id,
        ).where(col(RelationshipTypeDefinition.project_id) == project_id)
    ).rowcount  # type: ignore[attr-defined]

    resolution_contracts_updated = session.execute(
        _scoped(
            update(EntityResolutionContract)
            .where(col(EntityResolutionContract.entity_type_name) == old_name)
            .values(entity_type_name=new_name),
            tenant_id,
            EntityResolutionContract.tenant_id,
        ).where(col(EntityResolutionContract.project_id) == project_id)
    ).rowcount  # type: ignore[attr-defined]

    project_schemas_updated = _rewrite_project_schemas_entity_type(
        session,
        project_id=project_id,
        old_name=old_name,
        new_name=new_name,
    )

    session.flush()
    return RenameReport(
        entities_updated=report_entities,
        relationship_endpoints_updated=rels_from + rels_to,
        resolution_contracts_updated=resolution_contracts_updated,
        project_schemas_updated=project_schemas_updated,
    )


# ---------------------------------------------------------------------------
# rename_relationship_type
# ---------------------------------------------------------------------------


def rename_relationship_type(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    old_name: str,
    new_name: str,
) -> RenameReport:
    """Rename a relationship type and backfill every dependent
    row. Parallels :func:`rename_entity_type` but for the
    ``relationship_type_definitions`` table.

    Backfills:
      - ``entity_relationships.relationship_type``
      - ``ontology_schemas.relationship_types[*].name`` (project-
        local JSONB entries)
    """
    _validate_name("old_name", old_name)
    _validate_name("new_name", new_name)
    source = _get_relationship_type_or_404(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=old_name,
    )
    if old_name == new_name:
        return RenameReport()

    collision = select(RelationshipTypeDefinition).where(
        col(RelationshipTypeDefinition.name) == new_name
    )
    collision = _scoped(collision, tenant_id, RelationshipTypeDefinition.tenant_id)
    collision = collision.where(col(RelationshipTypeDefinition.project_id) == project_id)
    if session.scalar(collision) is not None:
        raise NameCollisionError(f"relationship type {new_name!r} already exists in this tenant")

    source.name = new_name
    session.add(source)
    try:
        session.flush()
    except IntegrityError as exc:
        # No rollback here — endpoint owns session lifecycle.
        raise NameCollisionError(
            f"relationship type {new_name!r} already exists in this tenant"
        ) from exc

    rels_updated = session.execute(
        _scoped(
            update(EntityRelationship)
            .where(col(EntityRelationship.relationship_type) == old_name)
            .values(relationship_type=new_name),
            tenant_id,
            EntityRelationship.tenant_id,
        ).where(col(EntityRelationship.project_id) == project_id)
    ).rowcount  # type: ignore[attr-defined]

    project_schemas_updated = _rewrite_project_schemas_relationship_type(
        session,
        project_id=project_id,
        old_name=old_name,
        new_name=new_name,
    )

    session.flush()
    return RenameReport(
        relationships_updated=rels_updated,
        project_schemas_updated=project_schemas_updated,
    )


def rename_entity_type_property(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    type_name: str,
    old_property: str,
    new_property: str,
) -> RenameReport:
    """Rename a property on one entity type and migrate matching entity JSONB keys."""
    return _rename_entity_type_property(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        type_name=type_name,
        old_property=old_property,
        new_property=new_property,
        entity_property_rename_cap=_ENTITY_PROPERTY_RENAME_CAP,
    )


__all__ = [
    "EntityCountTooLargeError",
    "InvalidNameError",
    "NameCollisionError",
    "PropertyNotFoundError",
    "RenameReport",
    "TypeNotFoundError",
    "rename_entity_type",
    "rename_entity_type_property",
    "rename_relationship_type",
]
