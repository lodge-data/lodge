"""Relationship-type auto-create helpers for tabular ontology approval."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import STRATUM_WORLD, EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.entity_types import (
    DuplicateNameError,
    InvalidPropertyError,
    create_type_definition,
)
from backend.modules.ontology.relationship_types import (
    UnknownCardinalityError,
    UnknownEntityTypeError,
    create_relationship_type,
)
from backend.modules.ontology.semantic_fact_lift.contracts import (
    SemanticFactLiftConfigError,
    compile_semantic_fact_lift_specs,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.lineage import resolve_relationship_target


def _ensure_relationship_types_for_proposal(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    mapping_config: dict[str, Any],
    actor_id: uuid.UUID | None,
) -> None:
    """Create any missing relationship types referenced by the proposal.

    Mirrors :func:`_ensure_entity_type_for_proposal`. The proposer
    generates per-table relationship names (often ``"references_<other_table>"``)
    that the validator's strict ``_relationship_type_exists`` check
    would reject -- forcing the operator to manually create each
    relationship type before approving. Approval is the operator's
    explicit endorsement of the proposal; auto-create makes that
    endorsement a one-click action.

    The from/to entity types come from the proposal's own ``entity_type``
    (source) and the relationship entry's ``target_entity_type`` field
    (which the rule proposer sets from the target table's display
    name -- ``backend/modules/ontology/tabular_mapping.py`` around the
    ``relationship_mappings`` builder). If ``target_entity_type`` is
    missing (LLM proposal that didn't surface it), skip that entry --
    the validator will then reject it with a clear error message
    rather than auto-creating something with no proper from/to.

    Cardinality defaults to ``many_to_many`` -- the safest fit for a
    relationship inferred from row-level joins. Operator can refine
    via the relationship-types admin page later.
    """
    raw_relationships = mapping_config.get("relationship_mappings") or []
    if not isinstance(raw_relationships, list):
        raw_relationships = []
    from_entity_type = str(mapping_config.get("entity_type") or "").strip()
    if not from_entity_type:
        return
    seen: set[str] = set()
    for entry in raw_relationships:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("relationship_type") or "").strip()
        target_entity_type, target_stratum = _relationship_target_entity_type(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entry=entry,
        )
        if not name or not target_entity_type or name in seen:
            continue
        seen.add(name)
        _ensure_many_to_many_relationship_type(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            from_entity_type=from_entity_type,
            to_entity_type=target_entity_type,
            to_stratum=target_stratum,
            description=(
                f"Auto-created from tabular ontology proposal: "
                f"{from_entity_type} -> {target_entity_type}."
            ),
            actor_id=actor_id,
        )
    try:
        semantic_fact_lifts = compile_semantic_fact_lift_specs(
            mapping_config,
            default_fact_entity_type=from_entity_type,
        )
    except SemanticFactLiftConfigError as exc:
        raise MappingValidationError(str(exc)) from exc
    for lift in semantic_fact_lifts:
        for relationship in lift.relationships:
            name = relationship.relationship_type
            if not name or name in seen:
                continue
            from_role = lift.endpoint_roles[relationship.from_role]
            to_role = lift.endpoint_roles[relationship.to_role]
            semantic_from_entity_type = relationship.from_entity_type or from_role.entity_type
            semantic_to_entity_type = relationship.to_entity_type or to_role.entity_type
            if not semantic_from_entity_type or not semantic_to_entity_type:
                continue
            seen.add(name)
            _ensure_many_to_many_relationship_type(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                name=name,
                from_entity_type=semantic_from_entity_type,
                to_entity_type=semantic_to_entity_type,
                description=(
                    "Auto-created from tabular semantic fact-lift proposal: "
                    f"{semantic_from_entity_type} -> {semantic_to_entity_type}."
                ),
                actor_id=actor_id,
            )


def _ensure_many_to_many_relationship_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    name: str,
    from_entity_type: str,
    to_entity_type: str,
    description: str,
    actor_id: uuid.UUID | None,
    to_stratum: str | None = None,
) -> None:
    live_stmt = (
        select(RelationshipTypeDefinition.id)
        .where(col(RelationshipTypeDefinition.name) == name)
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    )
    if tenant_id is None:
        live_stmt = live_stmt.where(col(RelationshipTypeDefinition.tenant_id).is_(None))
    else:
        live_stmt = live_stmt.where(col(RelationshipTypeDefinition.tenant_id) == tenant_id)
    live_stmt = live_stmt.where(col(RelationshipTypeDefinition.project_id) == project_id)
    if session.scalar(live_stmt) is not None:
        return
    _ensure_target_entity_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=from_entity_type,
        actor_id=actor_id,
    )
    _ensure_target_entity_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=to_entity_type,
        actor_id=actor_id,
        stratum=to_stratum,
    )
    try:
        create_relationship_type(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            display_name=name.replace("_", " ").title(),
            from_entity_type=from_entity_type,
            to_entity_type=to_entity_type,
            cardinality="many_to_many",
            description=description,
            created_by=actor_id,
        )
    except DuplicateNameError:
        return
    except UnknownEntityTypeError as exc:
        raise MappingValidationError(
            f"cannot auto-create relationship type {name!r}: {exc}"
        ) from exc
    except UnknownCardinalityError as exc:
        raise MappingValidationError(
            f"cannot auto-create relationship type {name!r}: {exc}"
        ) from exc
    except InvalidPropertyError as exc:
        raise MappingValidationError(
            f"cannot auto-create relationship type {name!r}: {exc}"
        ) from exc


def _relationship_target_entity_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entry: dict[str, Any],
) -> tuple[str, str | None]:
    """Resolve (target entity type, declared stratum) for auto-create.

    The pipeline and mapping editors can construct a relationship join
    from a target mapping alone. Older drafts may omit target_entity_type,
    so infer it from target_mapping_id when possible instead of forcing
    operators to create the relationship type manually first. The target
    mapping's declared stratum rides along so a placeholder type created
    for this relationship lands in the right stratum.
    """

    target_mapping = None
    raw_target_mapping_id = entry.get("target_mapping_id")
    if raw_target_mapping_id:
        try:
            target_mapping_id = uuid.UUID(str(raw_target_mapping_id))
        except (TypeError, ValueError):
            target_mapping_id = None
        if target_mapping_id is not None:
            target_mapping = resolve_relationship_target(
                session, target_mapping_id, project_id=project_id, tenant_id=tenant_id
            )
    target_config = dict(target_mapping.mapping_config or {}) if target_mapping else {}
    stratum = str(target_config.get("stratum") or "").strip() or None
    explicit = str(entry.get("target_entity_type") or "").strip()
    if explicit:
        return explicit, stratum
    return str(target_config.get("entity_type") or "").strip(), stratum


def _ensure_target_entity_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    name: str,
    actor_id: uuid.UUID | None,
    stratum: str | None = None,
) -> None:
    """Create a placeholder entity type so a relationship's to_entity_type
    reference resolves. The placeholder has no properties -- the
    operator can add them if they later approve a mapping that
    materializes into this entity type. ``stratum`` comes from the
    target table's mapping when one exists; a placeholder created
    without one defaults to world and says so in its description, and
    the mapping that eventually claims the type redefines it if that
    was wrong."""
    live_stmt = (
        select(EntityTypeDefinition.id)
        .where(col(EntityTypeDefinition.name) == name)
        .where(col(EntityTypeDefinition.deprecated_at).is_(None))
    )
    if tenant_id is None:
        live_stmt = live_stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        live_stmt = live_stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    live_stmt = live_stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    if session.scalar(live_stmt) is not None:
        return
    try:
        create_type_definition(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            display_name=name.replace("_", " ").title(),
            properties=[],
            stratum=stratum or STRATUM_WORLD,
            description=(
                f"Auto-created as relationship target during tabular "
                f"ontology approval. Add properties when the source "
                f"table for {name!r} is mapped."
                + (
                    " Stratum defaulted to world; redefine the type before "
                    "mapping operational objects onto it."
                    if not stratum
                    else ""
                )
            ),
            created_by=actor_id,
        )
    except DuplicateNameError:
        return
    except InvalidPropertyError as exc:
        raise MappingValidationError(
            f"cannot auto-create relationship target entity type {name!r}: {exc}"
        ) from exc
