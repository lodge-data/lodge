"""Config grammar and SQL clauses for the ontology query node's filters.

Owns the ``property_filters`` (typed ``key:op:value`` strings, reusing the
entity API's property-filter grammar) and ``linked_to`` (relationship
EXISTS probe) config keys. Shared by the pipeline validation layer, which
parses configs at save time, and the node runtime, which parses again and
builds the SQL clauses at execution time.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import ColumnElement, TextClause, any_, exists, literal, or_, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets.types import AssetKind
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.ontology.property_filters import (
    PROJECT_ENTITY_IDS_SQL,
    PROJECT_RELATIONSHIP_IDS_SQL,
    PropertyFilter,
    build_property_filter_clause,
    parse_property_filters,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql

LINKED_TO_DIRECTIONS = ("either", "outgoing", "incoming")

# Single source of truth for the query/report limit bound: the node schema,
# the runtime clamps, and save-time validation all read this. Three inlined
# copies of "500" drifted independently (schema raised, runtime clamped,
# validation rejected) - never again.
ONTOLOGY_QUERY_MAX_LIMIT = 50_000
ONTOLOGY_QUERY_DEFAULT_LIMIT = 1_000


def query_limit_exceeded_error(
    records: str, limit: int, narrow: str
) -> ManagedPipelineValidationError:
    """The failure for a Find records step whose match set is larger than its limit.

    Both record kinds read ``limit + 1`` rows and raise this when the extra row
    exists, so a step never publishes a silently truncated result. The message
    states the limit that was hit and the way out: raise it, or narrow.
    """
    if limit < ONTOLOGY_QUERY_MAX_LIMIT:
        fix = f"Raise limit (maximum {ONTOLOGY_QUERY_MAX_LIMIT:,}) or narrow {narrow}."
    else:
        fix = (
            f"The limit is already at its maximum of {ONTOLOGY_QUERY_MAX_LIMIT:,}; narrow {narrow}."
        )
    return ManagedPipelineValidationError(
        f"More {records} match than the configured limit of {limit:,}; the step "
        f"failed instead of dropping records. {fix}"
    )


OBJECT_STATE_OPS = ("is", "is_not", "has_none", "has_any")


@dataclass(frozen=True)
class ObjectStateSpec:
    """Validated ``object_state`` config: filter by operational state.

    ``is`` / ``is_not`` compare against ``values``; ``has_none`` selects
    objects never placed in any state; ``has_any`` selects objects with
    some state.
    """

    op: str
    values: tuple[str, ...]


def parse_object_state(raw: Any) -> Optional["ObjectStateSpec"]:
    """Validate the node's ``object_state`` config value."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ManagedPipelineValidationError("object_state must be an object")
    op = str(raw.get("op") or "").strip()
    if op not in OBJECT_STATE_OPS:
        raise ManagedPipelineValidationError(f"object_state.op must be one of {OBJECT_STATE_OPS}")
    values = tuple(str(item).strip() for item in (raw.get("values") or []) if str(item).strip())
    if op in ("is", "is_not") and not values:
        raise ManagedPipelineValidationError(
            f"object_state.op {op!r} requires at least one state in values"
        )
    return ObjectStateSpec(op=op, values=values)


def inherited_object_states(
    session: Session, *, project_id: uuid.UUID, tenant_id: Optional[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Survivor id -> the state it inherits from a merged member.

    Only survivors with no state row of their own appear: a survivor's own row
    wins. Computed once per query and handed to ``object_state_clause``, whose
    correlated probe reads the stored rows and cannot follow a merge itself.
    """
    from backend.modules.ontology.operations.merged_object_state import inherited_state_index

    return {
        survivor_id: row.state
        for survivor_id, row in inherited_state_index(
            session, project_id=project_id, tenant_id=tenant_id
        ).items()
    }


def object_state_clause(
    spec: "ObjectStateSpec",
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    entity_id_col: Any = None,
    inherited_states: Optional[dict[uuid.UUID, str]] = None,
) -> ColumnElement[bool]:
    """Correlated EXISTS over ontology_object_states.

    ``is`` -> has a state row in values; ``is_not`` -> has no state row in
    values (covers never-stated objects too); ``has_none`` -> no state row
    at all; ``has_any`` -> some state row.

    ``entity_id_col`` picks which entity the probe correlates to: the
    outer query's Entity by default, or an alias (the linked endpoint
    inside ``linked_to_clause``).

    ``inherited_states`` (see ``inherited_object_states``) makes a survivor
    that has no row of its own count as being in the state it inherits from a
    merged member, so a merge neither hides its state from ``is`` nor makes it
    look never-placed to ``has_none``.
    """
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    correlated_id = entity_id_col if entity_id_col is not None else col(Entity.id)
    probe = (
        select(literal(1))
        .select_from(OntologyObjectState)
        .where(
            col(OntologyObjectState.entity_id) == correlated_id,
            col(OntologyObjectState.project_id) == project_id,
            (
                col(OntologyObjectState.tenant_id).is_(None)
                if tenant_id is None
                else or_(
                    col(OntologyObjectState.tenant_id).is_(None),
                    col(OntologyObjectState.tenant_id) == tenant_id,
                )
            ),
        )
    )
    if spec.op in ("is", "is_not"):
        probe = probe.where(col(OntologyObjectState.state).in_(list(spec.values)))
    clause: ColumnElement[bool] = exists(probe)
    if inherited_states:
        inheriting = [
            survivor_id
            for survivor_id, state in inherited_states.items()
            if spec.op in ("has_none", "has_any") or state in spec.values
        ]
        # One array bind, however many survivors inherit a state.
        clause = or_(
            clause,
            correlated_id == any_(literal(inheriting, type_=ARRAY(PG_UUID(as_uuid=True)))),
        )
    if spec.op in ("is_not", "has_none"):
        return ~clause
    return clause


@dataclass(frozen=True)
class LinkedToSpec:
    """Validated ``linked_to`` config for the ontology query node."""

    relationship_type: str | None
    target_entity_type: str | None
    target_entity_id: uuid.UUID | None
    direction: str
    # Optional condition on the LINKED endpoint's operational state, so
    # a query can say "shipments carried_on a route whose state is
    # uncovered" instead of over-selecting every linked shipment.
    target_object_state: ObjectStateSpec | None = None


def parse_query_property_filter_groups(raw: Any) -> list[list[PropertyFilter]]:
    """Validate ``property_filters``: a list whose items are either one
    'key:op:value' condition or an OR-group of them (list of strings).
    Items AND together; conditions inside a group OR together."""
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ManagedPipelineValidationError(
            "property_filters must be a list of conditions or OR-groups"
        )
    groups: list[list[PropertyFilter]] = []
    try:
        for item in raw:
            wires = [str(member) for member in item] if isinstance(item, list) else [str(item)]
            if not wires:
                continue
            groups.append(parse_property_filters(wires))
    except ValueError as exc:
        raise ManagedPipelineValidationError(f"invalid property_filters: {exc}") from exc
    return groups


def parse_query_property_filters(raw: Any) -> list[PropertyFilter]:
    """Flat view of every condition (validation/summary callers)."""
    return [condition for group in parse_query_property_filter_groups(raw) for condition in group]


def parse_linked_to(raw: Any) -> Optional[LinkedToSpec]:
    """Validate the node's ``linked_to`` config value."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ManagedPipelineValidationError("linked_to must be an object")
    relationship_type = str(raw.get("relationship_type") or "").strip()
    target_entity_type = str(raw.get("target_entity_type") or "").strip()
    target_entity_id_value = raw.get("target_entity_id")
    target_entity_id_raw = (
        ""
        if isinstance(target_entity_id_value, dict)
        else str(target_entity_id_value or "").strip()
    )
    direction = str(raw.get("direction") or "either").strip()
    if direction not in LINKED_TO_DIRECTIONS:
        raise ManagedPipelineValidationError(
            "linked_to.direction must be one of: " + ", ".join(LINKED_TO_DIRECTIONS)
        )
    if not relationship_type and not target_entity_type and not target_entity_id_value:
        raise ManagedPipelineValidationError(
            "linked_to requires relationship_type, target_entity_type, or target_entity_id"
        )
    try:
        target_entity_id = uuid.UUID(target_entity_id_raw) if target_entity_id_raw else None
    except ValueError as exc:
        raise ManagedPipelineValidationError("linked_to.target_entity_id must be a UUID") from exc
    try:
        target_object_state = parse_object_state(raw.get("target_object_state"))
    except ManagedPipelineValidationError as exc:
        raise ManagedPipelineValidationError(
            f"linked_to.target_object_state invalid: {exc}"
        ) from exc
    return LinkedToSpec(
        relationship_type=relationship_type or None,
        target_entity_type=target_entity_type or None,
        target_entity_id=target_entity_id,
        direction=direction,
        target_object_state=target_object_state,
    )


def property_filter_clauses(
    session: Session,
    filters: list[PropertyFilter],
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> list[ColumnElement[bool]]:
    """Correlated EXISTS clauses for the parsed property filters.

    The query node exports its rows, so a filter never matches a property the
    reader may not export; row-level security already hides unreadable values.
    """
    if not filters:
        return []
    from backend.modules.ontology.property_values.service import (
        property_definitions_for_project,
    )

    definitions_by_name = property_definitions_for_project(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    try:
        return build_property_filter_clause(
            filters,
            target="entity",
            project_id=project_id,
            tenant_id=tenant_id,
            definitions_by_name=definitions_by_name,
            operation="export",
        )
    except ValueError as exc:
        raise ManagedPipelineValidationError(f"invalid property_filters: {exc}") from exc


def property_filter_group_clauses(
    session: Session,
    groups: list[list[PropertyFilter]],
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> list[ColumnElement[bool]]:
    """One clause per AND-item; OR-groups become or_() of their probes."""
    clauses: list[ColumnElement[bool]] = []
    for group in groups:
        group_clauses = property_filter_clauses(
            session,
            group,
            project_id=project_id,
            tenant_id=tenant_id,
        )
        if not group_clauses:
            continue
        clauses.append(group_clauses[0] if len(group_clauses) == 1 else or_(*group_clauses))
    return clauses


def _export_admitted(
    kind: AssetKind, id_sql: str, candidates_sql: str, project_id: uuid.UUID, tag: str
) -> TextClause:
    """``id_sql`` is admitted for export; one denial probe per statement.

    ``tag`` keeps the bind names of each probe distinct within one statement.
    """
    prefix = f"linked_{tag}_{kind.value}_export"
    predicate, params = operation_admitted_sql(
        kind=kind,
        id_sql=id_sql,
        candidate_ids_sql=candidates_sql.replace(":project_id", f":{prefix}_project"),
        operation="export",
        prefix=prefix,
        project_param=f"{prefix}_project",
    )
    if not params:
        return text(predicate)
    return text(predicate).bindparams(**params, **{f"{prefix}_project": project_id})


def linked_to_probe(
    spec: LinkedToSpec,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    entity_side: Any,
    other_side: Any,
    candidate: Any,
    tag: str,
    inherited_states: Optional[dict[uuid.UUID, str]] = None,
):
    linked = aliased(Entity, name="export_linked_entity")
    probe = (
        select(EntityRelationship.id, linked.id)
        .select_from(EntityRelationship)
        .where(
            entity_side == candidate,
            col(EntityRelationship.project_id) == project_id,
        )
    )
    if tenant_id is None:
        probe = probe.where(col(EntityRelationship.tenant_id).is_(None))
    else:
        probe = probe.where(col(EntityRelationship.tenant_id) == tenant_id)
    if spec.relationship_type:
        probe = probe.where(col(EntityRelationship.relationship_type) == spec.relationship_type)
    probe = probe.join(linked, col(linked.id) == other_side).where(
        # Relationships are intra-project, so this is defense in depth.
        col(linked.project_id) == project_id,
        _export_admitted(
            AssetKind.ENTITY,
            "export_linked_entity.id",
            PROJECT_ENTITY_IDS_SQL,
            project_id,
            tag,
        ),
        _export_admitted(
            AssetKind.RELATIONSHIP,
            "entity_relationships.id",
            PROJECT_RELATIONSHIP_IDS_SQL,
            project_id,
            tag,
        ),
    )
    if spec.target_entity_type:
        probe = probe.where(col(linked.entity_type) == spec.target_entity_type)
    if spec.target_entity_id:
        probe = probe.where(col(linked.id) == spec.target_entity_id)
    if spec.target_object_state:
        probe = probe.where(
            object_state_clause(
                spec.target_object_state,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_id_col=col(linked.id),
                inherited_states=inherited_states,
            )
        )
    return probe


def linked_to_clause(
    spec: LinkedToSpec,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    inherited_states: Optional[dict[uuid.UUID, str]] = None,
) -> ColumnElement[bool]:
    """Correlated EXISTS over entity_relationships joined to entities.

    ``outgoing`` matches relationships where the candidate entity is the
    ``from`` endpoint, ``incoming`` where it is the ``to`` endpoint, and
    ``either`` is the OR of both probes. Row-level security hides edges and
    endpoints the reader cannot read; neither the edge nor the linked endpoint
    may be one the reader may not export, so a hidden link cannot select rows.
    """

    outgoing = exists(
        linked_to_probe(
            spec,
            project_id=project_id,
            tenant_id=tenant_id,
            candidate=col(Entity.id),
            entity_side=col(EntityRelationship.from_entity_id),
            other_side=col(EntityRelationship.to_entity_id),
            tag="outgoing",
            inherited_states=inherited_states,
        )
    )
    incoming = exists(
        linked_to_probe(
            spec,
            project_id=project_id,
            tenant_id=tenant_id,
            candidate=col(Entity.id),
            entity_side=col(EntityRelationship.to_entity_id),
            other_side=col(EntityRelationship.from_entity_id),
            tag="incoming",
            inherited_states=inherited_states,
        )
    )
    if spec.direction == "outgoing":
        return outgoing
    if spec.direction == "incoming":
        return incoming
    return or_(outgoing, incoming)


__all__ = [
    "LINKED_TO_DIRECTIONS",
    "LinkedToSpec",
    "linked_to_clause",
    "parse_linked_to",
    "ONTOLOGY_QUERY_DEFAULT_LIMIT",
    "ONTOLOGY_QUERY_MAX_LIMIT",
    "query_limit_exceeded_error",
    "parse_query_property_filter_groups",
    "OBJECT_STATE_OPS",
    "inherited_object_states",
    "ObjectStateSpec",
    "object_state_clause",
    "parse_object_state",
    "parse_query_property_filters",
    "property_filter_group_clauses",
    "property_filter_clauses",
]
