"""Entity/relationship ref resolution and value rendering for typed graph effects."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import case
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    visible_scoped_row_or_none,
    visible_scoped_rows_by_id,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_parsing import (
    _required_type_name,
    _uuid_from_value,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.property_writes.action_writes import (
    is_dated_binding,
    map_dated_binding,
)

#: The run facts an effect may bind with ``{"run": "<field>"}``. A fixed
#: allowlist, rendered field by field in :func:`_render_run_field`; never an
#: attribute lookup on the run row.
RUN_BINDING_FIELDS = frozenset(
    {
        "id",
        "proposed_by",
        "proposed_at",
        "approved_by",
        "approved_at",
        "executed_by",
        "executed_at",
        "proposed_by_name",
        "approved_by_name",
        "executed_by_name",
    }
)


def _unsupplied_parameter(value: Any, run: OntologyOperationRun) -> bool:
    """Whether this binding names a parameter the run never received.

    Distinct from a parameter supplied AS null, which is a real instruction to
    clear the property and renders normally.
    """

    if is_dated_binding(value):
        return _unsupplied_parameter(value["value"], run)
    return (
        isinstance(value, dict)
        and "value" not in value
        and "parameter" in value
        and str(value["parameter"]) not in dict(run.parameters or {})
    )


def _render_property_map(
    raw: Any,
    run: OntologyOperationRun,
    context: _EffectContext,
) -> dict[str, Any]:
    """Render an effect's property bindings, dropping the unsupplied ones.

    A binding whose parameter the run never received is OMITTED rather than
    rendered as None. Writing the None would blank a property that already
    holds a real value, on the authority of an operation that was told nothing
    about it -- destructive, and invisible, because the write looks identical
    to a deliberate clear.

    This matters most for the adapters that establish their own parameters. An
    agent asked to read six fields off a document and able to find four must be
    able to report the four; before this, the two it honestly omitted would
    have nulled whatever was already known.
    """

    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise OperationValidationError("effect properties must be an object")
    return {
        str(key): _render_value(value, run, context)
        for key, value in raw.items()
        if not _unsupplied_parameter(value, run)
    }


def _render_value(value: Any, run: OntologyOperationRun, context: _EffectContext) -> Any:
    if isinstance(value, str) and "{{parameters." in value:
        raise OperationValidationError(
            "effect parameter bindings use {'parameter': '<name>'}, not template strings"
        )
    if not isinstance(value, dict):
        return value
    if "$parameter" in value:
        raise OperationValidationError(
            "effect parameter bindings use 'parameter', not '$parameter'"
        )
    if is_dated_binding(value):
        # A time-varying value and when it began: both halves bind like any
        # value, and the action write records it dated (action_writes). An
        # unsupplied ``valid_from`` parameter renders as None, which means
        # "from when the action executed".
        return map_dated_binding(value, lambda half: _render_value(half, run, context))
    if "value" in value:
        return value["value"]
    if "parameter" in value:
        return dict(run.parameters or {}).get(str(value["parameter"]))
    if "target_property" in value:
        return context.target_properties([str(value["target_property"])]).get(
            str(value["target_property"])
        )
    if "run" in value:
        return _render_run_field(value["run"], run, context)
    if value.get("target_entity_id"):
        return str(context.target.id)
    if value.get("operation_run_id"):
        return str(run.id)
    if value.get("now"):
        # The one instant these effects apply, so every effect and every
        # related item that binds it records the same time.
        return context.applied_at.isoformat()
    return value


def _render_run_field(field: Any, run: OntologyOperationRun, context: _EffectContext) -> Any:
    """One allowlisted fact of the executing run: user ids as UUID strings,
    times as ISO 8601, ``None`` when the run has no such fact (an ungated run
    was never approved).

    ``proposed_at`` is the run's creation time. ``executed_at`` is the moment
    these effects apply: the run's own column is stamped only when execution
    finishes, after the effects have rendered. ``executed_by`` is stamped when
    execution starts, before any effect renders, so it is the executing user.

    The ``*_by_name`` fields are the display names of the same people the
    ``*_by`` fields name, ``None`` when the run names nobody (deleting an
    account clears the ``*_by`` field), or the person is not in the run's
    tenant, a platform account, or an owner or member of the run's project, or
    has no name set.
    """
    if field == "id":
        return str(run.id)
    if field == "proposed_by":
        return _uuid_text(run.proposed_by)
    if field == "proposed_at":
        return _time_text(run.created_at)
    if field == "approved_by":
        return _uuid_text(run.approved_by)
    if field == "approved_at":
        return _time_text(run.approved_at)
    if field == "executed_by":
        return _uuid_text(run.executed_by)
    if field == "executed_at":
        return _time_text(run.executed_at or context.applied_at)
    if field == "proposed_by_name":
        return context.run_user_name(run, "proposed_by")
    if field == "approved_by_name":
        return context.run_user_name(run, "approved_by")
    if field == "executed_by_name":
        return context.run_user_name(run, "executed_by")
    raise OperationValidationError(
        f"effect run binding {field!r} is not one of {sorted(RUN_BINDING_FIELDS)}"
    )


def _uuid_text(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _time_text(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


#: Ref forms that name any number of records rather than exactly one.
MULTI_REF_PREFIXES = ("linked_all:", "param_all:")
#: Most records one multi ref may name in one run. A larger set is refused
#: before anything is written, so a run never applies to part of it.
MAX_REF_ENTITIES = 1000


#: The effect fields that hold an entity ref.
ENTITY_REF_FIELDS = ("entity_ref", "from_ref", "to_ref")


def is_multi_ref(raw_ref: Any) -> bool:
    return isinstance(raw_ref, str) and raw_ref.startswith(MULTI_REF_PREFIXES)


def multi_ref_fields(effect: dict[str, Any]) -> list[str]:
    """The fields of ``effect`` whose ref names any number of records."""
    return [field for field in ENTITY_REF_FIELDS if is_multi_ref(effect.get(field))]


def resolve_effect_entities(
    session: Session,
    run: OntologyOperationRun,
    context: _EffectContext,
    raw_ref: Any,
    exclude_refs: Any = None,
) -> list[Entity]:
    """The records ``raw_ref`` names, less every record ``exclude_refs`` names.

    ``exclude_refs`` is how one effect says "every bid but the winner": the
    exclusions are refs of any form, resolved like the ref itself.
    """
    entities = _resolve_entity_refs(session, run, context, raw_ref)
    if not exclude_refs:
        return entities
    excluded = {
        entity.id
        for ref in exclude_refs
        for entity in _resolve_entity_refs(session, run, context, ref)
    }
    return [entity for entity in entities if entity.id not in excluded]


def _resolve_entity_refs(
    session: Session,
    run: OntologyOperationRun,
    context: _EffectContext,
    raw_ref: Any,
) -> list[Entity]:
    """Resolve an entity ref that may name MULTIPLE entities, as a de-duped list.

    ``param_all:<name>`` resolves every entity id in the run's ``<name>``
    parameter, which must be an array of ids: link an escalation to each held
    job, or close every alert a person picked. An empty array is a clean no-op,
    like a ``linked_all`` with no links.

    ``linked_all:<rel>`` resolves EVERY entity connected to the target via the
    named relationship type (either direction) - e.g. ``linked_all:drafted_to``
    on an email_draft resolves every recipient person, so a send can mark them
    all contacted and a person tied to several parishes is never emailed twice.
    Unlike the single ``linked:<rel>`` form, multiple links are the point, not an
    error, and ZERO links is a clean no-op (an empty list, NOT an error): a
    parish with a draft but no ``drafted_to`` edges just means there is nobody to
    mark, and the send/parish-mark still succeed. The set is de-duped so a person
    reached by two edges is marked once. Every other ref form names a single
    entity and is returned as a one-element list via :func:`_resolve_entity_ref`.
    """
    ref = str(raw_ref or "target")
    if ref.startswith("param_all:"):
        return _parameter_entities(session, run, ref)
    if not is_multi_ref(ref):
        return [_resolve_entity_ref(session, run, context, raw_ref)]
    relationship_type = ref.split(":", 1)[1]
    if not relationship_type:
        raise OperationValidationError("linked_all entity ref requires a relationship type")
    linked_ids = _linked_ids(session, relationship_type, context.target.id)
    _require_ref_size(ref, len(linked_ids), bounded=True)
    loaded = visible_scoped_rows_by_id(session, Entity, linked_ids)
    entities: list[Entity] = []
    for linked_id in linked_ids:
        entity = loaded.get(linked_id)
        if entity is None:
            raise OperationValidationError(f"entity ref {ref!r} points at a missing entity")
        _validate_scoped_entity(run, entity)
        entities.append(entity)
    return entities


def _linked_ids(session: Session, relationship_type: str, target_id: uuid.UUID) -> list[uuid.UUID]:
    """The distinct records linked to the target, in id order.

    Reads only the other endpoint's id, de-duplicated in SQL and stopped one
    past the cap, so a target with very many links costs a bounded read rather
    than loading every relationship row before the cap refuses the run.
    """
    other = case(
        (col(EntityRelationship.from_entity_id) == target_id, EntityRelationship.to_entity_id),
        else_=EntityRelationship.from_entity_id,
    )
    statement = (
        select(other)
        .where(EntityRelationship.relationship_type == relationship_type)
        .where(
            or_(
                col(EntityRelationship.from_entity_id) == target_id,
                col(EntityRelationship.to_entity_id) == target_id,
            )
        )
        .where(other != target_id)
        .where(branch_scope_clause(EntityRelationship))
        .group_by(other)
        .order_by(other)
        .limit(MAX_REF_ENTITIES + 1)
    )
    return list(session.exec(statement).all())


def _parameter_entities(session: Session, run: OntologyOperationRun, ref: str) -> list[Entity]:
    name = ref.split(":", 1)[1]
    if not name:
        raise OperationValidationError("param_all entity ref requires a parameter name")
    raw_ids = dict(run.parameters or {}).get(name)
    if raw_ids is None:
        raw_ids = []
    if not isinstance(raw_ids, list):
        raise OperationValidationError(
            f"entity ref {ref!r}: parameter {name!r} must be an array of entity ids"
        )
    _require_ref_size(ref, len(raw_ids))
    ids = [
        _uuid_from_value(raw_id, f"entity ref {ref!r} item {index}")
        for index, raw_id in enumerate(raw_ids)
    ]
    loaded = visible_scoped_rows_by_id(session, Entity, ids)
    entities: list[Entity] = []
    seen: set[uuid.UUID] = set()
    for index, entity_id in enumerate(ids):
        entity = loaded.get(entity_id)
        # A record of another project reads as missing, so a caller-supplied
        # id never confirms that something exists outside the run's project.
        if (
            entity is None
            or entity.archived_at is not None
            or entity.project_id != run.project_id
            or entity.tenant_id != run.tenant_id
        ):
            raise OperationValidationError(f"entity ref {ref!r} item {index} was not found")
        if entity.id not in seen:
            seen.add(entity.id)
            entities.append(entity)
    return entities


def _require_ref_size(ref: str, count: int, *, bounded: bool = False) -> None:
    """Refuse a ref over the cap. ``bounded``: ``count`` came from a read stopped past the cap."""
    if count > MAX_REF_ENTITIES:
        named = f"more than {MAX_REF_ENTITIES}" if bounded else str(count)
        raise OperationValidationError(
            f"entity ref {ref!r} names {named} records; one run may name at most "
            f"{MAX_REF_ENTITIES}, so split the work across runs"
        )


def resolve_operation_entity_refs(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    raw_ref: Any,
) -> list[Entity]:
    """Resolve the operation entity-ref language outside graph effects.

    Adapters use the same target/parameter/relationship reference semantics as
    effect schemas, so ontology configuration has one way to identify actors.
    Created-entity refs remain effect-local and therefore resolve only when an
    effect context actually contains them.
    """
    return _resolve_entity_refs(
        session,
        run,
        _EffectContext(target=target, session=session),
        raw_ref,
    )


def _resolve_entity_ref(
    session: Session,
    run: OntologyOperationRun,
    context: _EffectContext,
    raw_ref: Any,
) -> Entity:
    ref = str(raw_ref or "target")
    if ref == "target":
        return context.target
    if ref.startswith("entity:"):
        return scoped_entity_by_id(session, run, ref.split(":", 1)[1], f"entity ref {ref!r}")
    if ref.startswith("created:"):
        key = ref.split(":", 1)[1]
        entity = context.created_entities.get(key)
        if entity is None:
            raise OperationValidationError(f"created entity ref {key!r} is unavailable")
        return entity
    if ref.startswith("param:"):
        raw_id = dict(run.parameters or {}).get(ref.split(":", 1)[1])
        return scoped_entity_by_id(session, run, raw_id, f"entity ref {ref!r}")
    if ref.startswith("linked:"):
        # The entity connected to the TARGET via the named relationship type
        # (either direction) - e.g. linked:drafted_to on an email_draft
        # resolves the person it was drafted to. Exactly one match required:
        # zero is a broken link, several is ambiguous - both are config
        # errors the operator must see, never a silent pick.
        relationship_type = ref.split(":", 1)[1]
        if not relationship_type:
            raise OperationValidationError("linked entity ref requires a relationship type")
        target_id = context.target.id
        rows = list(
            session.exec(
                select(EntityRelationship)
                .where(EntityRelationship.relationship_type == relationship_type)
                .where(
                    or_(
                        col(EntityRelationship.from_entity_id) == target_id,
                        col(EntityRelationship.to_entity_id) == target_id,
                    )
                )
                .where(branch_scope_clause(EntityRelationship))
                .limit(3)
            ).all()
        )
        linked_ids = {
            row.to_entity_id if row.from_entity_id == target_id else row.from_entity_id
            for row in rows
        }
        linked_ids.discard(target_id)
        if not linked_ids:
            raise OperationValidationError(
                f"entity ref {ref!r}: the target has no {relationship_type} link"
            )
        if len(linked_ids) > 1:
            raise OperationValidationError(
                f"entity ref {ref!r}: the target has multiple {relationship_type} "
                "links; use a param ref to pick one"
            )
        entity = session.get(Entity, next(iter(linked_ids)))
        if entity is None:
            raise OperationValidationError(f"entity ref {ref!r} points at a missing entity")
        _validate_scoped_entity(run, entity)
        return entity
    if ref.startswith("target_property_entity:"):
        # The entity NAMED by a property on the TARGET - e.g.
        # target_property_entity:target_parish on an email_draft resolves the
        # parish the draft is for so a send can move it to "contacted". The
        # property value is either an entity id (preferred, unambiguous) or a
        # canonical name resolved within the run's project/tenant and visible in
        # the checked-out branch. A missing value, a missing target, or an
        # ambiguous name are all loud config errors the operator must see.
        prop = ref.split(":", 1)[1]
        if not prop:
            raise OperationValidationError("target_property_entity ref requires a property name")
        raw_value = context.target_properties([prop]).get(prop)
        if raw_value is None or (isinstance(raw_value, str) and not raw_value.strip()):
            raise OperationValidationError(
                f"entity ref {ref!r}: the target has no {prop!r} value to resolve"
            )
        candidate_id: uuid.UUID | None
        try:
            candidate_id = uuid.UUID(str(raw_value))
        except (TypeError, ValueError):
            candidate_id = None
        if candidate_id is not None:
            by_id = visible_scoped_row_or_none(session, Entity, candidate_id)
            if by_id is None:
                raise OperationValidationError(
                    f"entity ref {ref!r}: no entity with id {raw_value!r}"
                )
            _validate_scoped_entity(run, by_id)
            return by_id
        name = str(raw_value).strip()
        stmt = select(Entity).where(
            Entity.project_id == run.project_id,
            Entity.canonical_name == name,
        )
        stmt = tenant_filter(stmt, Entity, run.tenant_id)
        stmt = stmt.where(branch_scope_clause(Entity))
        matches = list(session.exec(stmt.limit(3)).all())
        if not matches:
            raise OperationValidationError(
                f"entity ref {ref!r}: no entity named {name!r} in this project"
            )
        if len(matches) > 1:
            raise OperationValidationError(
                f"entity ref {ref!r}: multiple entities named {name!r}; "
                f"set {prop!r} to an entity id to disambiguate"
            )
        return matches[0]
    if ref.startswith(MULTI_REF_PREFIXES):
        raise OperationValidationError(
            f"entity ref {ref!r} names several records, and this field takes one; use "
            "linked:<relationship> or param:<parameter> here"
        )
    raise OperationValidationError(f"unsupported entity ref {ref!r}; use {ENTITY_REF_FORMS}")


#: Every entity ref form, for errors that name the fix.
ENTITY_REF_FORMS = (
    "target, entity:<id>, param:<parameter>, created:<ref>, linked:<relationship>, "
    "target_property_entity:<property>, or (where several records are allowed) "
    "linked_all:<relationship> or param_all:<parameter>"
)


def _resolve_relationship_ref(
    session: Session,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
) -> EntityRelationship:
    raw_ref = effect.get("relationship_ref")
    if raw_ref:
        ref = str(raw_ref)
        if not ref.startswith("param:"):
            raise OperationValidationError("relationship_ref must use param:<name>")
        relationship_id = _uuid_from_value(
            dict(run.parameters or {}).get(ref.split(":", 1)[1]),
            f"relationship ref {ref!r}",
        )
        relationship = visible_scoped_row_or_none(session, EntityRelationship, relationship_id)
        if relationship is None:
            raise OperationValidationError(f"relationship ref {ref!r} was not found")
        _validate_scoped_relationship(run, relationship)
        return relationship

    relationship_type = _required_type_name(effect.get("relationship_type"), "relationship_type")
    from_entity = _resolve_entity_ref(session, run, context, effect.get("from_ref"))
    to_entity = _resolve_entity_ref(session, run, context, effect.get("to_ref"))
    relationship = _find_relationship(session, run, from_entity, to_entity, relationship_type)
    if relationship is None:
        raise OperationValidationError("relationship lookup did not match an existing edge")
    return relationship


def _find_relationship(
    session: Session,
    run: OntologyOperationRun,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> EntityRelationship | None:
    stmt = select(EntityRelationship).where(
        EntityRelationship.project_id == run.project_id,
        EntityRelationship.from_entity_id == from_entity.id,
        EntityRelationship.to_entity_id == to_entity.id,
        EntityRelationship.relationship_type == relationship_type,
    )
    stmt = tenant_filter(stmt, EntityRelationship, run.tenant_id)
    return session.exec(stmt).first()


def scoped_entity_by_id(
    session: Session, run: OntologyOperationRun, raw_id: Any, label: str
) -> Entity:
    """Load an entity by id from the run's branch view, inside the run's project and tenant."""
    entity = visible_scoped_row_or_none(session, Entity, _uuid_from_value(raw_id, label))
    if entity is None:
        raise OperationValidationError(f"{label} was not found")
    _validate_scoped_entity(run, entity)
    return entity


def _validate_scoped_entity(run: OntologyOperationRun, entity: Entity) -> None:
    if entity.project_id != run.project_id or entity.tenant_id != run.tenant_id:
        raise OperationValidationError("effect entity is outside operation scope")


def _validate_scoped_relationship(
    run: OntologyOperationRun,
    relationship: EntityRelationship,
) -> None:
    if relationship.project_id != run.project_id or relationship.tenant_id != run.tenant_id:
        raise OperationValidationError("effect relationship is outside operation scope")
