"""The one entry point every Lodge edit of a property calls, and its deferral scope.

``note_source_edit`` plans an edit's source writes at once, so an edit that
cannot reach its source is refused before anything is written anywhere:
nothing a source syncs is ever changed in Lodge only. Sending waits for the end of the enclosing
``source_writeback_scope``: an operation run opens one around all of its
effects (``run_effect_scope``), so its writes go out only after every effect
succeeded, still inside the run's savepoint. Outside a scope (a manual edit),
the edit is sent immediately, before the caller commits.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_profiles.hand_edits import (
    HandEdit,
    NotAppliedReason,
    not_applied_entries,
)
from backend.modules.ontology.source_writeback.execute import (
    EditContext,
    SourceWritebackRefused,
    send_plans,
)
from backend.modules.ontology.source_writeback.plan import PropertyPlan, plan_edit


@dataclass
class PendingWrites:
    """Edits planned inside one scope, sent together when it closes."""

    items: list[tuple[list[PropertyPlan], EditContext]] = field(default_factory=list)
    outcomes: list[dict[str, Any]] = field(default_factory=list)
    #: Values the edits carried that did not become the record's value.
    not_applied: list[dict[str, Any]] = field(default_factory=list)
    #: Hand edits a person's later decision replaced.
    replaced_hand_edits: list[dict[str, Any]] = field(default_factory=list)


_PENDING: ContextVar[PendingWrites | None] = ContextVar("source_writeback_pending", default=None)


def _refuse_unwritable(plans: list[PropertyPlan]) -> None:
    refused = [
        {
            "property": plan.property_name,
            "mapping_id": str(planned.mapping.id),
            "mapping_name": planned.mapping.name,
            "status": "refused",
            "message": planned.unwritable,
            "locations": [],
            "lodge_value": plan.lodge_value,
            "source_value": None,
            "read_value": planned.source.read_value,
            "source_current_values": [],
            "writeback_id": None,
        }
        for plan in plans
        for planned in plan.sources
        if planned.unwritable is not None and not planned.deferred
    ]
    if refused:
        message = " ".join(
            f"{item['property']!r} cannot be written to its source: {item['message']}"
            for item in refused
        )
        raise SourceWritebackRefused(message, refused)


def note_source_edit(
    session: Session,
    entity: Entity,
    values: Mapping[str, Any],
    *,
    temporal: Mapping[str, str],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
    request_key: str | None = None,
    retry_mapping_id: uuid.UUID | None = None,
    background: bool = False,
    edited_at: datetime | None = None,
    branch_baseline: bool = False,
) -> list[dict[str, Any]]:
    """Write ``values`` (property -> new Lodge value) back to their source cells.

    Returns the outcomes when sent now, or ``[]`` when an enclosing scope
    sends them. Raises ``SourceWritebackRefused`` when the mapping refuses
    the edit.
    """
    if not values:
        return []
    plans = [
        plan
        for plan in plan_edit(
            session, entity, values, temporal=temporal, branch_baseline=branch_baseline
        )
        if plan.sources
    ]
    if retry_mapping_id is not None:
        for plan in plans:
            plan.sources = [
                source for source in plan.sources if source.mapping.id == retry_mapping_id
            ]
        plans = [plan for plan in plans if plan.sources]
    if not plans:
        return []
    _refuse_unwritable(plans)
    edit = EditContext(
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        actor_id=actor_id,
        operation_run_id=operation_run_id,
        request_key=request_key or str(operation_run_id or uuid.uuid4()),
        background=background,
        edited_at=edited_at or utcnow(),
    )
    pending = _PENDING.get()
    if pending is not None:
        pending.items.append((plans, edit))
        return []
    return send_plans(session, [(plan, edit) for plan in plans])


def report_not_applied(
    entity: Entity, properties: Mapping[str, Any], reasons: Mapping[str, NotAppliedReason]
) -> None:
    """Tell the enclosing scope which of ``properties`` the record did not take, and why."""
    pending = _PENDING.get()
    if pending is None:
        return
    pending.not_applied.extend(not_applied_entries(entity, properties, reasons))


def report_replaced_hand_edits(entity: Entity, edits: Mapping[str, HandEdit]) -> None:
    """Tell the enclosing scope which hand edits a person's decision replaced."""
    pending = _PENDING.get()
    if pending is None:
        return
    pending.replaced_hand_edits.extend(
        {
            "entity_id": str(entity.id),
            "property": name,
            "previous_value": edit.value,
            "edited_by": edit.actor_id,
            "edited_at": edit.at,
        }
        for name, edit in edits.items()
    )


@contextmanager
def source_writeback_scope(session: Session) -> Iterator[PendingWrites]:
    """Collect source writes until the block succeeds, then send them.

    Nested scopes join the outermost one. A block that raises sends nothing.
    """
    if _PENDING.get() is not None:
        yield PendingWrites()
        return
    pending = PendingWrites()
    token = _PENDING.set(pending)
    try:
        yield pending
    finally:
        _PENDING.reset(token)
    # A run that sets one property twice writes only its final value.
    latest: dict[tuple[uuid.UUID, str], tuple[PropertyPlan, EditContext]] = {}
    for plans, edit in pending.items:
        for plan in plans:
            latest[(plan.entity.id, plan.property_name)] = (plan, edit)
    pending.outcomes.extend(send_plans(session, list(latest.values())))
    session.flush()


def note_manual_edit(
    session: Session,
    entity: Entity,
    *,
    flat: Mapping[str, Any] | None,
    dated: Mapping[str, str],
    previous: Mapping[str, Any],
    actor_id: uuid.UUID | None,
) -> list[dict[str, Any]]:
    """Write back what a person's edit changed, once Lodge holds it (not yet committed).

    ``dated`` names each time-varying property the edit recorded, with its
    history value type: the value written back is the one the entity now
    shows, so a dated value that does not become the latest writes nothing.
    """
    current = dict(entity.properties or {})
    values = {name: value for name, value in (flat or {}).items() if value != previous.get(name)}
    for name in dated:
        if current.get(name) != previous.get(name):
            values[name] = current.get(name)
    return note_source_edit(
        session,
        entity,
        values,
        temporal={name: dated[name] for name in dated if name in values},
        actor_id=actor_id,
        operation_run_id=None,
    )


__all__ = [
    "PendingWrites",
    "SourceWritebackRefused",
    "note_manual_edit",
    "note_source_edit",
    "report_not_applied",
    "report_replaced_hand_edits",
    "source_writeback_scope",
]
