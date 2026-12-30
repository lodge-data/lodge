"""CRUD for project-scoped entity type definitions.

The DB enforces uniqueness on ``(tenant_id, project_id, name)``; this layer
enforces the JSONB property shape that JSONB itself can't validate (see
``validation.py``), plus the ``parent_type`` DAG invariants below.

Deprecation: ``deprecate_type_definition`` sets ``deprecated_at``
without removing the row. Existing entities tagged with the
type retain attribution; the admin UI surfaces the deprecation
state so new projects don't pick the type out of the picker.
``undeprecate_type_definition`` clears the timestamp.

Hard delete is reserved for "the type was never used"
scenarios. The endpoint surfaces both — operators choose
deprecate (preserves attribution) or delete (only when
unreferenced).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
)
from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TEMPORAL,
    STRATUM_WORLD,
    UNDATED_PROPERTY_TYPES,
    EntityTypeDefinition,
)
from backend.modules.ontology.entity_types.branch_changes import (
    record_type_change,
    record_type_created,
)
from backend.modules.ontology.entity_types.operational_config_validation import (
    validate_operational_config,
)
from backend.modules.ontology.entity_types.parent_type_validation import validate_parent_type
from backend.modules.ontology.entity_types.time_binding import apply_time_binding_change
from backend.modules.ontology.entity_types.validation import (
    DuplicateNameError,
    _validate_name,
    _validate_stratum,
    require_temporal_decisions,
    validate_avatar_property,
    validate_geo_binding,
    validate_geo_track_binding,
    validate_properties,
    validate_time_binding,
)
from backend.modules.ontology.foreign_inbound import require_type_dependents_acknowledged
from backend.modules.ontology.geo.bindings import (
    apply_geo_binding_change,
    invalidate_geo_bindings,
)
from backend.modules.ontology.geo.track_bindings import apply_geo_track_binding_change
from backend.modules.ontology.property_values.service import (
    ensure_property_definitions,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
    visible_row_for_kind,
)

logger = logging.getLogger(__name__)


def _ensure_branch_owned(
    session: Session,
    row: EntityTypeDefinition,
) -> EntityTypeDefinition:
    return ensure_working_copy(
        session,
        row,
        resource_kind="entity_type",
        display_name=row.display_name,
    )


def _resolve_geo_placement(
    session: Session,
    row: EntityTypeDefinition,
    *,
    previous_binding: dict[str, Any],
    defer_placement: bool = False,
) -> None:
    """Bring the type's entities on or off the map after a binding write.

    Declaring a binding that places nothing is the failure this closes: the
    type saves, the map stays empty, and there is no error to point at. So the
    placement pass runs in the SAME transaction as the type write, and a type
    too large to place inside a request refuses the write outright
    (:class:`GeoPlacementTooLargeError`) instead of committing a binding whose
    entities are silently unplaced.

    ``defer_placement`` trades that same-transaction guarantee for a resumable
    one: the binding saves and the caller owns finishing the placement. Only a
    caller that will actually drive ``place_entity_type_page`` to completion may
    pass it, which is why it is off by default and never inferred from size.
    """

    # The row just written may carry a new ``geo_track_binding`` even when the
    # static binding is unchanged, so the declarations cache drops here, once,
    # for every type write, before the structural compare below.
    invalidate_geo_bindings(session)
    apply_geo_binding_change(
        session,
        project_id=row.project_id,
        tenant_id=row.tenant_id,
        entity_type=row.name,
        previous_binding=previous_binding,
        next_binding=row.geo_binding,
        defer_placement=defer_placement,
    )


def _require_project_id(project_id: uuid.UUID | None) -> uuid.UUID:
    if project_id is None:
        raise ValueError("project_id is required for ontology entity types")
    return project_id


def _require_temporal_decisions(
    *,
    row: Optional[EntityTypeDefinition],
    name: str,
    properties: list[dict[str, Any]],
    geo_binding: dict[str, Any],
) -> None:
    """Every new property states whether it changes over time, whoever writes the type."""

    # Imported here: property_writes reads entity type definitions.
    from backend.modules.ontology.property_writes.schema import declared_timeline_names

    existing = {str(p.get("name")) for p in (row.properties if row else None) or []}
    declared = declared_timeline_names(properties, geo_binding)
    undecided = [
        str(prop["name"])
        for prop in properties
        if isinstance(prop, dict)
        and prop.get("name") not in existing
        and prop.get("name") not in declared
        and PROPERTY_TEMPORAL not in prop
        and prop.get("type") not in UNDATED_PROPERTY_TYPES
    ]
    require_temporal_decisions(entity_type=name, undecided=undecided)


def _validate_parent_type(session: Session, **kwargs: Any) -> None:
    validate_parent_type(session, lookup=get_type_definition_by_name, **kwargs)


def create_type_definition(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    name: str,
    display_name: str,
    description: Optional[str] = None,
    properties: Optional[list[dict[str, Any]]] = None,
    operational_config: Optional[dict[str, Any]] = None,
    geo_binding: Optional[dict[str, Any]] = None,
    geo_track_binding: Optional[dict[str, Any]] = None,
    time_binding: Optional[dict[str, Any]] = None,
    defer_geo_placement: bool = False,
    type_aliases: Optional[list[str]] = None,
    stratum: str = STRATUM_WORLD,
    parent_type: Optional[str] = None,
    icon: Optional[str] = None,
    color: Optional[str] = None,
    summary_card: Optional[dict[str, Any]] = None,
    avatar_property: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
) -> EntityTypeDefinition:
    """Create a new entity type definition. Raises
    :class:`DuplicateNameError` on (project, name) collision.
    Raises :class:`InvalidPropertyError` on bad name or property
    shape, :class:`InvalidStratumError` on an out-of-set stratum,
    :class:`InvalidParentTypeError` on a bad DAG parent reference."""

    _validate_name(name)
    project_id = _require_project_id(project_id)
    if (
        get_type_definition_by_name(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
        )
        is not None
    ):
        raise DuplicateNameError(f"entity type name {name!r} already exists for this project")
    props = properties or []
    op_config = operational_config or {}
    binding = geo_binding or {}
    track_binding = geo_track_binding or {}
    when_binding = time_binding or {}
    validate_properties(props)
    _require_temporal_decisions(
        row=None, name=name, properties=props, geo_binding=geo_binding or {}
    )
    validate_operational_config(op_config)
    validate_geo_binding(binding, properties=props)
    validate_geo_track_binding(track_binding, properties=props)
    validate_time_binding(when_binding, properties=props)
    if avatar_property:
        validate_avatar_property(avatar_property, properties=props)
    _validate_stratum(stratum)
    _validate_parent_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        child_name=name,
        child_stratum=stratum,
        parent_type=parent_type,
    )
    row = EntityTypeDefinition(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        name=name,
        display_name=display_name,
        description=description,
        properties=props,
        operational_config=op_config,
        geo_binding=binding,
        geo_track_binding=track_binding,
        time_binding=when_binding,
        type_aliases=[str(a) for a in (type_aliases or [])],
        stratum=stratum,
        parent_type=parent_type,
        icon=icon,
        color=color,
        summary_card=summary_card or {},
        avatar_property=avatar_property,
        created_by=created_by,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise DuplicateNameError(
            f"entity type name {name!r} already exists for this project"
        ) from exc
    record_type_created(session, row, actor_id=created_by)
    # Inline entries reference the project-level canonical vocabulary;
    # create missing canonical definitions on first use (never double entry).
    ensure_property_definitions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entries=props,
        created_by=created_by,
    )
    # ``Entity.entity_type`` is a free-form string column, so entities can
    # already carry this type's name before any definition existed for it.
    # Creating the definition with a binding must place them.
    _resolve_geo_placement(session, row, previous_binding={}, defer_placement=defer_geo_placement)
    return row


def get_type_definition(session: Session, type_id: uuid.UUID) -> Optional[EntityTypeDefinition]:
    """Fetch by id. Returns ``None`` when not found.

    Inside a branch this follows the branch's ledger, as relationship types do:
    a forked type answers with its working copy and a type the branch deleted
    answers ``None`` instead of the Main row it replaced.
    """
    return visible_row_for_kind(session, EntityTypeDefinition, type_id, resource_kind="entity_type")


def get_type_definition_by_name(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    name: str,
) -> Optional[EntityTypeDefinition]:
    """Fetch by (tenant_id, project_id, name)."""
    project_id = _require_project_id(project_id)
    stmt = select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    stmt = stmt.where(branch_scope_clause(EntityTypeDefinition))
    stmt = stmt.order_by(col(EntityTypeDefinition.project_branch_id).desc().nullslast())
    return session.scalar(stmt)


def entity_type_mark(definition: Optional[EntityTypeDefinition]) -> dict[str, Optional[str]]:
    """The type's chosen icon and color, drawn where an entity has no picture.

    One shape for every reader that draws an entity's type mark (the workspace
    listing, the entity reads), so the surfaces cannot drift apart.
    """
    if definition is None:
        return {"entity_type_icon": None, "entity_type_color": None}
    return {"entity_type_icon": definition.icon, "entity_type_color": definition.color}


def list_type_definitions(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    include_deprecated: bool = False,
) -> list[EntityTypeDefinition]:
    """List the project's entity type registry, ordered by name. Deprecated
    types are excluded by default — admin UIs that need to
    surface them pass ``include_deprecated=True``."""
    project_id = _require_project_id(project_id)
    stmt = select(EntityTypeDefinition)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    stmt = stmt.where(branch_scope_clause(EntityTypeDefinition))
    if not include_deprecated:
        stmt = stmt.where(col(EntityTypeDefinition.deprecated_at).is_(None))
    stmt = stmt.order_by(col(EntityTypeDefinition.name))
    return list(session.scalars(stmt))


def update_type_definition(
    session: Session,
    *,
    type_id: uuid.UUID,
    display_name: Optional[str] = None,
    description: Optional[str] = None,
    properties: Optional[list[dict[str, Any]]] = None,
    operational_config: Optional[dict[str, Any]] = None,
    geo_binding: Optional[dict[str, Any]] = None,
    geo_track_binding: Optional[dict[str, Any]] = None,
    time_binding: Optional[dict[str, Any]] = None,
    defer_geo_placement: bool = False,
    type_aliases: Optional[list[str]] = None,
    stratum: Optional[str] = None,
    parent_type: Optional[str] = None,
    icon: Optional[str] = None,
    color: Optional[str] = None,
    summary_card: Optional[dict[str, Any]] = None,
    avatar_property: Optional[str] = None,
    clear_fields: Optional[set[str]] = None,
) -> Optional[EntityTypeDefinition]:
    """Partial update. ``None`` = "don't touch". The ``name`` and
    ``tenant_id`` and ``project_id`` fields are scope-immutable: rotating either
    requires DELETE + create. Returns ``None`` when not found.

    ``stratum`` and ``parent_type`` are re-validated together: when either
    changes, the resulting (stratum, parent_type) pair must satisfy the same
    DAG invariants as create (same-project, non-deprecated, same-stratum
    parent; no cycle). Raises :class:`InvalidStratumError` /
    :class:`InvalidParentTypeError` on violation.

    ``properties``, ``geo_binding`` and ``geo_track_binding`` are likewise
    re-validated together: a PATCH that renames a property named by either
    binding, or removes it, is rejected rather than persisting a binding that
    points at nothing. Whenever the effective GEO binding changes, the type's
    entities are re-placed in this same transaction. A track binding change
    re-places nothing -- motion is read from the source DataTable at query time,
    so there is no derived sidecar to bring up to date."""
    row = get_type_definition(session, type_id)
    if row is None:
        return None
    row = _ensure_branch_owned(session, row)
    clear_fields = clear_fields or set()
    if properties is not None:
        _require_temporal_decisions(
            row=row,
            name=row.name,
            properties=properties,
            geo_binding=geo_binding if geo_binding is not None else (row.geo_binding or {}),
        )
    previous_binding = dict(row.geo_binding or {})
    previous_track_binding = dict(row.geo_track_binding or {})
    previous_time_binding = dict(row.time_binding or {})
    if display_name is not None:
        row.display_name = display_name
    if description is not None:
        row.description = description
    if properties is not None or geo_binding is not None or "geo_binding" in clear_fields:
        effective_properties = properties if properties is not None else row.properties
        effective_binding = (
            {}
            if "geo_binding" in clear_fields
            else geo_binding
            if geo_binding is not None
            else previous_binding
        )
        validate_geo_binding(effective_binding, properties=effective_properties)
        row.geo_binding = effective_binding
    # Re-validated on the SAME trigger as geo_binding, including a bare
    # ``properties`` PATCH: renaming or removing a property the track binding
    # names must be refused here, because the only other symptom is a fleet
    # that silently stops having any history.
    if (
        properties is not None
        or geo_track_binding is not None
        or "geo_track_binding" in clear_fields
    ):
        effective_properties = properties if properties is not None else row.properties
        effective_track_binding = (
            {}
            if "geo_track_binding" in clear_fields
            else geo_track_binding
            if geo_track_binding is not None
            else dict(row.geo_track_binding or {})
        )
        validate_geo_track_binding(effective_track_binding, properties=effective_properties)
        row.geo_track_binding = effective_track_binding
    # Same trigger again for the valid-time binding: a bare ``properties``
    # PATCH that renames or removes a bound date property is refused here,
    # because the only other symptom is a type that quietly goes timeless.
    if properties is not None or time_binding is not None or "time_binding" in clear_fields:
        effective_properties = properties if properties is not None else row.properties
        effective_time_binding = (
            {}
            if "time_binding" in clear_fields
            else time_binding
            if time_binding is not None
            else previous_time_binding
        )
        validate_time_binding(effective_time_binding, properties=effective_properties)
        row.time_binding = effective_time_binding
    # Same trigger once more: renaming or removing the image property would
    # otherwise leave every entity quietly back on its kind mark.
    if "avatar_property" in clear_fields:
        row.avatar_property = None
    elif properties is not None or avatar_property is not None:
        effective_avatar = avatar_property if avatar_property is not None else row.avatar_property
        if effective_avatar:
            validate_avatar_property(
                effective_avatar,
                properties=properties if properties is not None else row.properties,
            )
        row.avatar_property = effective_avatar
    if properties is not None:
        validate_properties(properties)
        row.properties = properties
        ensure_property_definitions(
            session,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            entries=properties,
        )
    if operational_config is not None:
        validate_operational_config(operational_config)
        row.operational_config = operational_config
    if type_aliases is not None:
        row.type_aliases = [str(a) for a in type_aliases]
    parent_provided = parent_type is not None or "parent_type" in clear_fields
    if stratum is not None or parent_provided:
        effective_stratum = stratum if stratum is not None else row.stratum
        effective_parent = (
            None
            if "parent_type" in clear_fields
            else parent_type
            if parent_type is not None
            else row.parent_type
        )
        _validate_stratum(effective_stratum)
        _validate_parent_type(
            session,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            child_name=row.name,
            child_stratum=effective_stratum,
            parent_type=effective_parent,
        )
        row.stratum = effective_stratum
        row.parent_type = effective_parent
    if "icon" in clear_fields:
        row.icon = None
    elif icon is not None:
        row.icon = icon
    if "color" in clear_fields:
        row.color = None
    elif color is not None:
        row.color = color
    # Display preference, not an integrity contract: the client parser drops
    # unknown keys and unresolvable property names, so the only guard needed
    # here is the payload bound the route enforces. Clearing returns the type
    # to the built-in curated card.
    if "summary_card" in clear_fields:
        row.summary_card = {}
    elif summary_card is not None:
        row.summary_card = summary_card
    session.add(row)
    session.flush()
    _resolve_geo_placement(
        session, row, previous_binding=previous_binding, defer_placement=defer_geo_placement
    )
    apply_time_binding_change(
        session,
        project_id=row.project_id,
        tenant_id=row.tenant_id,
        entity_type=row.name,
        previous_binding=previous_time_binding,
        next_binding=row.time_binding,
    )
    if dict(row.geo_binding or {}) == previous_binding:
        # The static transition above was a no-op; the history it places from
        # may still have changed.
        apply_geo_track_binding_change(
            session,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            entity_type=row.name,
            static_binding=row.geo_binding,
            previous_binding=previous_track_binding,
            next_binding=row.geo_track_binding,
            defer_placement=defer_geo_placement,
        )
    record_type_change(session, row)
    return row


def deprecate_type_definition(
    session: Session, type_id: uuid.UUID, *, acknowledge_dependents: bool = False
) -> Optional[EntityTypeDefinition]:
    """Soft-deprecate. Entities tagged with the type retain attribution; admin UIs
    hide deprecated types from pickers. Idempotent: re-deprecating refreshes the
    timestamp. Returns ``None`` when not found. Raises ``TypeDependentsError``
    while other projects use the type, unless ``acknowledge_dependents``."""
    row = get_type_definition(session, type_id)
    if row is None:
        return None
    require_type_dependents_acknowledged(session, row, acknowledge_dependents, "deprecate")
    row = _ensure_branch_owned(session, row)
    row.deprecated_at = utcnow()
    session.add(row)
    session.flush()
    record_type_change(session, row)
    return row


def undeprecate_type_definition(
    session: Session, type_id: uuid.UUID
) -> Optional[EntityTypeDefinition]:
    """Clear the deprecation timestamp."""
    row = get_type_definition(session, type_id)
    if row is None:
        return None
    row = _ensure_branch_owned(session, row)
    row.deprecated_at = None
    session.add(row)
    session.flush()
    record_type_change(session, row)
    return row


def delete_type_definition(
    session: Session, type_id: uuid.UUID, *, acknowledge_dependents: bool = False
) -> bool:
    """Hard delete. Returns True on success, False when not found. Raises
    ``TypeDependentsError`` while other projects use the type, unless
    ``acknowledge_dependents``. Entities of this project typed under it are not
    audited: ``Entity.entity_type`` is a free-form string column."""
    row = get_type_definition(session, type_id)
    if row is None:
        return False
    require_type_dependents_acknowledged(session, row, acknowledge_dependents, "delete")
    row = _ensure_branch_owned(session, row)
    # Deleting the declaration takes its entities off the map. Without this the
    # placement rows survive with nothing left to re-derive them from, so the
    # type keeps rendering after the operator removed it.
    previous_binding = dict(row.geo_binding or {})
    row.geo_binding = {}
    _resolve_geo_placement(session, row, previous_binding=previous_binding)
    if current_project_branch_id() is not None:
        record_working_copy_change(
            session,
            row,
            resource_kind="entity_type",
            display_name=row.display_name,
            change_type="deleted",
            details={"name": row.name, "stratum": row.stratum},
        )
    session.delete(row)
    session.flush()
    return True
