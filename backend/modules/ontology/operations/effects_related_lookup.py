"""Identity lookups and relationship upserts shared by collection effects."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import case, cast, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.registry.relationships import (
    create_relationship as registry_create_relationship,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.effect_shapes import RELATED_ITEM_RUN_SELECTORS
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import ensure_branch_relationship
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.property_writes.action_writes import (
    is_dated_binding,
    map_dated_binding,
)


def require_identity_property_readable(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity_type: str,
    identity_property: str,
) -> None:
    """Refuse a lookup on a property the caller cannot read on some record of the type.

    A hidden identity cannot be treated as an unmatched new entity. The answer
    depends only on the type and property, so one check covers every value.
    """
    candidates = select(Entity.id).where(
        Entity.project_id == run.project_id,
        Entity.entity_type == entity_type,
        col(Entity.archived_at).is_(None),
        branch_scope_clause(Entity),
    )
    candidate_ids = (
        tenant_filter(candidates, Entity, run.tenant_id)
        .with_only_columns(func.array_agg(Entity.id))
        .scalar_subquery()
    )
    hidden = func.lodge_hidden_properties("entity", candidate_ids).table_valued(
        "target_id", "property_name"
    )
    if session.scalar(
        select(
            select(1)
            .select_from(hidden)
            .where(hidden.c.property_name == identity_property)
            .exists()
        )
    ):
        raise OperationValidationError("operation identity input includes values you can't read")


def _entity_by_identity(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity_type: str,
    identity_property: str,
    identity: str,
    readable_checked: bool = False,
) -> Entity | None:
    """Return the ``entity_type`` record whose ``identity_property`` equals ``identity``.

    Pass ``readable_checked=True`` only when the caller already ran
    ``require_identity_property_readable`` for this type and property in this run.
    """
    return entities_by_identities(
        session,
        run=run,
        entity_type=entity_type,
        identity_property=identity_property,
        identities=[identity],
        readable_checked=readable_checked,
    ).get(identity)


def entities_by_identities(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity_type: str,
    identity_property: str,
    identities: list[str],
    readable_checked: bool = False,
) -> dict[str, Entity]:
    """Every ``entity_type`` record whose ``identity_property`` is one of ``identities``.

    ``identities`` are normalized (see :func:`_normalized_identity`). One query
    answers the whole collection: the readable-property projection is computed
    once per candidate row rather than once per candidate row per identity,
    which made an action over many items spend seconds in lookups.

    On a branch, the branch's working copy of a record wins over Main's. On
    Main, two records with one identity are ambiguous and refused.
    """
    if not readable_checked:
        require_identity_property_readable(
            session, run=run, entity_type=entity_type, identity_property=identity_property
        )
    wanted = sorted(set(identities))
    if not wanted:
        return {}
    scope = current_project_branch_id()
    identity_value = func.lower(
        cast(func.lodge_readable_properties("entity", Entity.id, Entity.properties), JSONB)[
            identity_property
        ].astext
    ).label("identity")
    stmt = select(Entity, identity_value).where(
        Entity.project_id == run.project_id,
        Entity.entity_type == entity_type,
        col(Entity.archived_at).is_(None),
        identity_value.in_(wanted),
        branch_scope_clause(Entity),
    )
    stmt = tenant_filter(stmt, Entity, run.tenant_id)
    if scope is not None:
        stmt = stmt.order_by(case((col(Entity.project_branch_id) == scope, 0), else_=1))
    found: dict[str, Entity] = {}
    for entity, identity in session.exec(stmt).all():
        if identity not in found:
            found[identity] = entity
        elif scope is None:
            raise OperationValidationError(
                f"multiple {entity_type} entities use {identity_property}={identity!r}"
            )
    return found


def _upsert_relationship(
    session: Session,
    *,
    run: OntologyOperationRun,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
    properties: dict[str, Any],
    envelope: ProjectionEnvelope | None,
) -> EntityRelationship:
    existing = session.exec(
        select(EntityRelationship).where(
            EntityRelationship.from_entity_id == from_entity.id,
            EntityRelationship.to_entity_id == to_entity.id,
            EntityRelationship.relationship_type == relationship_type,
            branch_scope_clause(EntityRelationship),
        )
    ).first()
    if existing is not None:
        relationship = ensure_branch_relationship(session, existing)
    else:
        relationship = registry_create_relationship(
            session,
            project_id=run.project_id,
            from_entity_id=from_entity.id,
            to_entity_id=to_entity.id,
            relationship_type=relationship_type,
            properties=properties,
            projection_envelope=envelope,
        )
    if properties:
        relationship.properties = {**dict(relationship.properties or {}), **properties}
        session.add(relationship)
        from backend.modules.ontology.property_values.service import (
            sync_relationship_property_values,
        )

        sync_relationship_property_values(session, relationship)
    return relationship


#: Binds a run selector (``{"run": ...}`` or ``{"now": true}``) the same way the
#: rest of the operation's effects render it.
RunBinder = Callable[[dict[str, Any]], Any]


def _render_item_map(raw: Any, item: dict[str, Any], bind_run: RunBinder) -> dict[str, Any]:
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise OperationValidationError("related entity properties must be an object")
    rendered: dict[str, Any] = {}
    for key, value in raw.items():
        if is_dated_binding(value):
            # Both halves bind like any property value; see action_writes.
            rendered[str(key)] = map_dated_binding(
                value, lambda half: _render_item_value(half, item, bind_run)
            )
        else:
            rendered[str(key)] = _render_item_value(value, item, bind_run)
    return rendered


def _render_item_value(value: Any, item: dict[str, Any], bind_run: RunBinder) -> Any:
    if not isinstance(value, dict):
        return value
    if "item_field" in value:
        return item.get(str(value["item_field"]))
    if "value" in value:
        return value["value"]
    if set(value) & RELATED_ITEM_RUN_SELECTORS:
        return bind_run(value)
    return value


def _normalized_identity(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized:
        raise OperationValidationError("related entity identity must not be empty")
    if len(normalized) > 512:
        raise OperationValidationError("related entity identity must be at most 512 characters")
    return normalized
