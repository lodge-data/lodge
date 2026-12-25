"""Batched, scoped entity lookup for pipeline steps that address existing entities.

The property writeback step and the video markers step both name entities from a
row column: by entity id, by canonical name, or by an indexed property value.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional, cast

from sqlalchemy import func, inspect, or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.nodes.ontology_writeback import (
    MATCH_BY_ENTITY_ID,
    MATCH_BY_NAME,
    MATCH_BY_PROPERTY,
)
from backend.modules.ontology.property_filters import text_property_match_clause
from backend.modules.ontology.property_values.scope import visible_property_clause

_LOOKUP_CHUNK = 500
_MATCH_MODES = (MATCH_BY_ENTITY_ID, MATCH_BY_NAME, MATCH_BY_PROPERTY)


@dataclass(frozen=True)
class EntityMatch:
    """How a step's rows name entities: which column, compared how."""

    match_by: str
    match_field: str
    match_property: str | None = None


def entity_match_from_config(config: dict[str, Any], *, step: str) -> EntityMatch:
    """The step's ``match_by`` / ``match_field`` / ``match_property`` settings.

    ``match_field`` defaults to the identity property, else to the match mode's
    own name (``entity_id`` or ``name``), the column such rows usually carry.
    """

    match_by = str(config.get("match_by") or MATCH_BY_ENTITY_ID).strip()
    if match_by not in _MATCH_MODES:
        raise ManagedPipelineValidationError(
            f"{step} match_by must be one of {list(_MATCH_MODES)!r}, not {match_by!r}"
        )
    match_property = str(config.get("match_property") or "").strip() or None
    if match_by == MATCH_BY_PROPERTY and match_property is None:
        raise ManagedPipelineValidationError(
            f"{step} needs config match_property when match_by is 'property'"
        )
    match_field = str(config.get("match_field") or "").strip() or match_property or match_by
    return EntityMatch(match_by=match_by, match_field=match_field, match_property=match_property)


def match_key(raw: Any, match_by: str) -> Optional[str]:
    """The lookup key a cell names, or None when it names nothing usable."""

    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if match_by == MATCH_BY_ENTITY_ID:
        try:
            return str(uuid.UUID(text))
        except ValueError:
            return None
    if match_by == MATCH_BY_NAME:
        return text.casefold()
    return text


def entities_by_key(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    entity_type: str,
    match_by: str,
    match_property: str | None,
    keys: list[str],
) -> tuple[dict[str, Entity], set[str]]:
    """Return unambiguous live entities named by the supplied identity keys.

    Branch copies supersede their Main entity. Two distinct entities behind
    one identity are reported as ambiguous instead of being guessed at.
    """

    candidates: dict[str, list[Entity]] = {}
    distinct = list(dict.fromkeys(keys))
    for start in range(0, len(distinct), _LOOKUP_CHUNK):
        chunk = distinct[start : start + _LOOKUP_CHUNK]
        property_value_column = col(OntologyPropertyValue.value_text)
        stmt = (
            select(Entity, property_value_column)
            if match_by == MATCH_BY_PROPERTY
            else select(Entity)
        )
        stmt = (
            stmt.where(Entity.project_id == project_id)
            .where(Entity.entity_type == entity_type)
            .where(col(Entity.archived_at).is_(None))
            .where(branch_scope_clause(Entity))
        )
        if tenant_id is None:
            stmt = stmt.where(col(Entity.tenant_id).is_(None))
        else:
            stmt = stmt.where(Entity.tenant_id == tenant_id)
        if match_by == MATCH_BY_ENTITY_ID:
            stmt = stmt.where(col(Entity.id).in_([uuid.UUID(key) for key in chunk]))
        elif match_by == MATCH_BY_NAME:
            stmt = stmt.where(func.lower(Entity.canonical_name).in_(chunk))
        else:
            assert match_property is not None
            values = inspect(OntologyPropertyValue).local_table.c
            tenant_clause = (
                values.tenant_id.is_(None)
                if tenant_id is None
                else or_(values.tenant_id.is_(None), values.tenant_id == tenant_id)
            )
            stmt = (
                stmt.join(
                    OntologyPropertyValue,
                    col(OntologyPropertyValue.entity_id) == col(Entity.id),
                )
                .where(col(OntologyPropertyValue.project_id) == project_id)
                .where(tenant_clause)
                .where(col(OntologyPropertyValue.property_name) == match_property)
                .where(col(OntologyPropertyValue.entity_id).is_not(None))
                .where(visible_property_clause(values, tenant_id=tenant_id))
                .where(text_property_match_clause(col(OntologyPropertyValue.value_text), chunk))
            )
        for result in session.exec(stmt).all():
            if match_by == MATCH_BY_PROPERTY:
                entity, property_value = cast(tuple[Entity, str | None], result)
            else:
                entity = cast(Entity, result)
                property_value = None
            if match_by == MATCH_BY_ENTITY_ID:
                key = str(entity.id)
            elif match_by == MATCH_BY_NAME:
                key = entity.canonical_name.casefold()
            else:
                key = str(property_value)
            candidates.setdefault(key, []).append(entity)

    branch_id = current_project_branch_id()
    found: dict[str, Entity] = {}
    ambiguous: set[str] = set()
    for key, matches in candidates.items():
        on_branch = [entity for entity in matches if entity.project_branch_id == branch_id]
        chosen = on_branch if branch_id is not None and on_branch else matches
        if len(chosen) > 1:
            ambiguous.add(key)
            continue
        found[key] = chosen[0]
    return found, ambiguous


__all__ = ["EntityMatch", "entities_by_key", "entity_match_from_config", "match_key"]
