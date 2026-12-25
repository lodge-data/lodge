"""A type's valid-time window, and how it lands on its entities.

The ontology already knows WHERE an entity is (``geo_binding``) and how it
MOVES (``geo_track_binding``). This is WHEN it holds: two date properties the
type names, read off each entity's property bag at sync and written to
``entities.valid_from`` / ``valid_to`` so the packed graph, the map replay
clock and as-of reads all use one pair of columns instead of parsing bags.

A property that is absent or unparseable leaves that side unbounded rather
than raising: a weather alert with no ``expires`` is still an alert, and a
sync that dies on one bad date would take the whole ingest with it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    TIME_BINDING_VALID_FROM,
    TIME_BINDING_VALID_TO,
    EntityTypeDefinition,
)

_CACHE_KEY = "lodge.ontology.time_bindings"

#: The re-derivation walks the type's entities in Python inside the caller's
#: transaction, exactly like a property rename, so it carries the same cap.
#: Above it an operator runs a batched script rather than having a type PATCH
#: hold a transaction open over a million rows.
ENTITY_CAP = 10_000


class EntityCountTooLargeError(ValueError):
    """The type has more entities than one request may re-derive."""


@dataclass(frozen=True)
class TimeBinding:
    valid_from_property: Optional[str] = None
    valid_to_property: Optional[str] = None


def time_binding_from_config(config: Any) -> Optional[TimeBinding]:
    """The binding a stored config declares, or ``None`` for ``{}`` / junk."""

    if not isinstance(config, dict) or not config:
        return None
    start = config.get(TIME_BINDING_VALID_FROM)
    end = config.get(TIME_BINDING_VALID_TO)
    start = start.strip() if isinstance(start, str) and start.strip() else None
    end = end.strip() if isinstance(end, str) and end.strip() else None
    if start is None and end is None:
        return None
    return TimeBinding(valid_from_property=start, valid_to_property=end)


#: The smallest number read as an epoch: 1e9 seconds is September 2001.
#: Anything smaller -- a year, a yyyymmdd integer, a count -- is not an
#: instant, and a feed that stamps seconds or milliseconds is always above
#: it. Milliseconds are told from seconds by magnitude: 1e11 seconds is the
#: year 5138, so a value that large can only be milliseconds.
EPOCH_FLOOR = 1_000_000_000
EPOCH_MILLISECONDS_FLOOR = 100_000_000_000


def parse_instant(value: Any) -> Optional[datetime]:
    """A property value as an aware UTC instant, or ``None`` when it is not one.

    Accepts ISO 8601 strings (a bare date means midnight UTC, a naive time is
    taken as UTC, a trailing ``Z`` is honoured), datetime/date objects, and
    Unix epochs in seconds or milliseconds as numbers or digit strings. Only
    numbers at or above ``EPOCH_FLOOR`` count as epochs: a year or a
    yyyymmdd integer is far below it and stays unbounded, so the two are not
    confused. Feeds that stamp their rows as epochs (USGS stamps a quake as
    milliseconds) can then declare the property in a time binding as is.
    """

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _instant_from_epoch(float(value))
    if isinstance(value, datetime):
        instant = value
    elif isinstance(value, date):
        instant = datetime(value.year, value.month, value.day)
    elif isinstance(value, str):
        digits = value.strip()
        if digits.isdigit() and int(digits) >= EPOCH_FLOOR:
            return _instant_from_epoch(float(digits))
        text = value.strip()
        if not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            instant = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc)


def _instant_from_epoch(number: float) -> Optional[datetime]:
    if number != number or number < EPOCH_FLOOR:  # NaN, or too small to be an epoch
        return None
    seconds = number / 1000.0 if number >= EPOCH_MILLISECONDS_FLOOR else number
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def valid_window(
    binding: TimeBinding, properties: Mapping[str, Any]
) -> tuple[Optional[datetime], Optional[datetime]]:
    """The (valid_from, valid_to) an entity's property bag declares."""

    start = (
        parse_instant(properties.get(binding.valid_from_property))
        if binding.valid_from_property
        else None
    )
    end = (
        parse_instant(properties.get(binding.valid_to_property))
        if binding.valid_to_property
        else None
    )
    return start, end


def rename_time_binding_property(
    config: Mapping[str, Any] | None,
    *,
    old_property: str,
    new_property: str,
) -> Optional[dict[str, Any]]:
    """Carry a window binding across a property rename, or ``None`` when unaffected.

    The twin of ``rename_geo_binding_property`` and needed for the same
    reason: a binding left naming the old key finds nothing on any entity,
    every window silently goes unbounded, and the replay clock stops hiding
    anything with no error anywhere.
    """

    if not isinstance(config, Mapping) or not config:
        return None
    updated = dict(config)
    changed = False
    for key in (TIME_BINDING_VALID_FROM, TIME_BINDING_VALID_TO):
        if updated.get(key) == old_property:
            updated[key] = new_property
            changed = True
    return updated if changed else None


def time_bindings_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, TimeBinding]:
    """Timed entity types for the project, in the checked-out branch's view.

    Read once per session per (project, tenant, branch), like the geo
    declarations: every property sync asks, so a project with no timed type
    pays one narrow query per session.
    """

    cache: dict[Any, dict[str, TimeBinding]] = session.info.setdefault(_CACHE_KEY, {})
    key = (project_id, tenant_id, current_project_branch_id())
    cached = cache.get(key)
    if cached is None:
        cached = _load_time_bindings(session, project_id=project_id, tenant_id=tenant_id)
        cache[key] = cached
    return cached


def invalidate_time_bindings(session: Session) -> None:
    session.info.pop(_CACHE_KEY, None)


def _load_time_bindings(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> dict[str, TimeBinding]:
    stmt = select(EntityTypeDefinition.name, EntityTypeDefinition.time_binding).where(
        col(EntityTypeDefinition.project_id) == project_id
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(branch_scope_clause(EntityTypeDefinition))
    # A branch working copy wins over the Main row it replaces, and a copy
    # that CLEARED the binding must shadow Main too, hence ``seen``.
    stmt = stmt.order_by(col(EntityTypeDefinition.project_branch_id).desc().nullslast())
    bindings: dict[str, TimeBinding] = {}
    seen: set[str] = set()
    for name, config in session.execute(stmt):
        if name in seen:
            continue
        seen.add(name)
        binding = time_binding_from_config(config)
        if binding is not None:
            bindings[name] = binding
    return bindings


def sync_entity_valid_windows(
    entities: Iterable[Entity], *, bindings_by_type: Mapping[str, TimeBinding]
) -> int:
    """Bring ``valid_from`` / ``valid_to`` in line with each entity's bag.

    An entity whose type has no binding is timeless, so a binding that was
    removed clears the columns it once filled. Returns how many rows changed;
    the caller owns the flush.
    """

    changed = 0
    for entity in entities:
        binding = bindings_by_type.get(entity.entity_type)
        start, end = (
            valid_window(binding, entity.properties or {}) if binding is not None else (None, None)
        )
        if entity.valid_from != start or entity.valid_to != end:
            entity.valid_from = start
            entity.valid_to = end
            changed += 1
    return changed


def apply_time_binding_change(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    previous_binding: Mapping[str, Any] | None,
    next_binding: Mapping[str, Any] | None,
    in_request: bool = True,
) -> int:
    """Re-derive every entity of the type when its binding changes.

    Runs in the caller's transaction, like a geo binding change re-places the
    type's entities: a binding that names a different property, or is
    cleared, must not leave windows derived from the old one on the rows.
    Entities on Main seen from a branch are copied on write first, so the
    change stays inside the branch. Returns how many entities changed.

    ``in_request`` refuses a type above ``ENTITY_CAP`` so an HTTP request is
    never held for an unbounded pass. A branch merge runs in a worker and must
    apply the binding it promotes whatever the type's size, so it passes False.
    """

    from backend.modules.ontology.operations.object_state import ensure_branch_entity

    invalidate_time_bindings(session)
    if dict(previous_binding or {}) == dict(next_binding or {}):
        return 0
    binding = time_binding_from_config(dict(next_binding or {}))
    stmt = (
        select(Entity)
        .where(Entity.project_id == project_id)
        .where(Entity.entity_type == entity_type)
        .where(col(Entity.archived_at).is_(None))
        .where(branch_scope_clause(Entity))
    )
    if tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(Entity.tenant_id == tenant_id)
    population = session.exec(select(func.count()).select_from(stmt.subquery())).one()
    if in_request and population > ENTITY_CAP:
        raise EntityCountTooLargeError(
            f"entity type {entity_type!r} has {population} entities, above the "
            f"{ENTITY_CAP} cap for an in-request valid-time re-derivation"
        )
    changed = 0
    for entity in session.exec(stmt.execution_options(yield_per=1000)):
        start, end = (
            valid_window(binding, entity.properties or {}) if binding is not None else (None, None)
        )
        if entity.valid_from == start and entity.valid_to == end:
            continue
        working = ensure_branch_entity(session, entity)
        working.valid_from = start
        working.valid_to = end
        session.add(working)
        changed += 1
    session.flush()
    return changed
