"""Entity type property rename migration."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_types.time_binding import (
    apply_time_binding_change,
    rename_time_binding_property,
)
from backend.modules.ontology.geo.bindings import (
    apply_geo_binding_change,
    rename_geo_binding_property,
)
from backend.modules.ontology.migration.common import (
    _ENTITY_PROPERTY_RENAME_CAP,
    EntityCountTooLargeError,
    NameCollisionError,
    PropertyNotFoundError,
    RenameReport,
    _get_entity_type_or_404,
    _scoped,
    _validate_name,
)

logger = logging.getLogger(__name__)


def rename_entity_type_property(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    type_name: str,
    old_property: str,
    new_property: str,
    entity_property_rename_cap: int = _ENTITY_PROPERTY_RENAME_CAP,
) -> RenameReport:
    """Rename a property on one entity type and migrate matching entity JSONB keys."""
    _validate_name("type_name", type_name)
    _validate_name("old_property", old_property)
    _validate_name("new_property", new_property)
    type_row = _get_entity_type_or_404(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=type_name,
    )
    if old_property == new_property:
        return RenameReport()

    properties = list(type_row.properties or [])
    index = next(
        (
            i
            for i, p in enumerate(properties)
            if isinstance(p, dict) and p.get("name") == old_property
        ),
        None,
    )
    if index is None:
        raise PropertyNotFoundError(
            f"property {old_property!r} not declared on entity type {type_name!r}"
        )

    collision = next(
        (p for p in properties if isinstance(p, dict) and p.get("name") == new_property),
        None,
    )
    if collision is not None:
        raise NameCollisionError(
            f"property {new_property!r} already declared on entity type {type_name!r}"
        )

    new_decl = dict(properties[index])
    new_decl["name"] = new_property
    properties[index] = new_decl
    type_row.properties = properties
    # This path writes the declaration directly instead of going through
    # ``update_type_definition``, so it also owns the geo binding: a binding
    # naming the renamed property would otherwise keep naming the old key,
    # every entity of the type would silently resolve to ``missing``, and the
    # map would empty with no error anywhere. Rename it alongside the
    # declaration and the entity JSONB keys below.
    previous_binding = dict(type_row.geo_binding or {})
    renamed_binding = rename_geo_binding_property(
        type_row.geo_binding,
        old_property=old_property,
        new_property=new_property,
    )
    if renamed_binding is not None:
        type_row.geo_binding = renamed_binding
    # Same ownership for the VALID-TIME binding, and the same silent failure
    # if it is skipped: a window naming the old key finds nothing and every
    # entity of the type quietly becomes timeless.
    previous_time_binding = dict(type_row.time_binding or {})
    renamed_time_binding = rename_time_binding_property(
        type_row.time_binding,
        old_property=old_property,
        new_property=new_property,
    )
    if renamed_time_binding is not None:
        type_row.time_binding = renamed_time_binding
    session.add(type_row)

    count_stmt = (
        select(func.count()).select_from(Entity).where(col(Entity.entity_type) == type_name)
    )
    count_stmt = _scoped(count_stmt, tenant_id, Entity.tenant_id)
    count_stmt = count_stmt.where(col(Entity.project_id) == project_id)
    entity_count = session.scalar(count_stmt) or 0
    if entity_count > entity_property_rename_cap:
        raise EntityCountTooLargeError(
            f"entity type {type_name!r} has {entity_count} entities, "
            f"above the {entity_property_rename_cap} cap for in-place "
            "property rename; run as a script with batched commits"
        )

    entities_updated = 0
    stmt = select(Entity).where(col(Entity.entity_type) == type_name)
    stmt = _scoped(stmt, tenant_id, Entity.tenant_id)
    stmt = stmt.where(col(Entity.project_id) == project_id)
    for entity in session.scalars(stmt):
        props = entity.properties or {}
        if old_property in props:
            new_props = dict(props)
            if new_property in new_props:
                logger.warning(
                    "entity %s: cannot migrate property - both %r and %r "
                    "already present; leaving as-is",
                    entity.id,
                    old_property,
                    new_property,
                )
                continue
            new_props[new_property] = new_props.pop(old_property)
            entity.properties = new_props
            session.add(entity)
            entities_updated += 1

    session.flush()
    # A rename that moved the binding is a binding change, and goes through the
    # one transition every other writer uses rather than an unconditional
    # re-place. The coordinates did not move, but every placement row records
    # which properties it was resolved from, and leaving those stale makes the
    # placement report point an operator at a property that no longer exists.
    # When the rename did NOT touch the binding the transition is a no-op,
    # which is correct: nothing the placement rows record has changed. The
    # rename cap above (``entity_property_rename_cap``) bounds this pass.
    apply_geo_binding_change(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=type_name,
        previous_binding=previous_binding,
        next_binding=type_row.geo_binding,
    )
    apply_time_binding_change(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=type_name,
        previous_binding=previous_time_binding,
        next_binding=type_row.time_binding,
    )
    return RenameReport(entities_updated=entities_updated)
