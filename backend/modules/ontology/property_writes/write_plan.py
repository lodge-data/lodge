"""The entity write path's property rules, applied before anything is written.

Every entity write surface (create, profile edit, bulk profile edit, the
in-app agent's batch writes) runs its properties through
:func:`prepare_property_write` against the entity type's :class:`WriteSchema`:

- a declared property's value is checked against its declared type and
  normalized where that is unambiguous (``values.coerce_property_value``);
  anything else is refused with :class:`PropertyWriteError` (422);
- an undeclared property is refused: the writer declares it on the type first
  and says there whether it changes over time (``temporal``). Two kinds of
  name are not new: one an active spreadsheet mapping writes onto the type
  (the mapping declares it, with a type), and one the edited record already
  holds (written before this rule); both are still kept from silent
  replacement below;
- a flat value that would replace a different value the entity already holds
  is refused unless the write names the property in ``corrects``: a value that
  changes is either a correction of a mistake or a change over time, and only
  the writer knows which. A change is written dated, on a temporal property;
- a property declared ``temporal: true`` (or a coordinate of a ``lat_lon`` geo
  binding declared ``temporal: true``) changes over time. A flat value for it
  would overwrite the one scalar the entity holds, so it is refused with a
  message that names the property and shows the exact dated alternative;
- a property the type does not mark temporal but the project already records
  as dated history on entities of the type (``WriteSchema.recorded``) is
  time-varying in the data, and is refused flat the same way: its scalar is
  the history's latest-value shadow, and a flat write would contradict it;
- a dated value ``{"value": ..., "valid_from": ..., "valid_to"?: ...}`` (or a
  list of them) is lifted out and written by :func:`write_dated_values` as
  entity time-series observations, the same governed rows the observations
  operation writes;
- a property of an unregistered type passes through untouched.

- a dated value whose ``valid_from`` is the same instant as its
  ``observed_at`` is refused: that records when the source was read, not when
  the fact began.

A ``None`` clears a flat value. A clear of a value that is the latest-value
shadow of the entity's own native history would blank a value the history
still holds: the profile route refuses it (:func:`kept_shadow_clears`) and the
overrides writer never applies it.

Dates are never invented: a dated value without ``valid_from`` is refused.
``observed_at`` (when the source reported the value) defaults to the time
Lodge recorded the write, which is a fact about this write, not a claim about
when the value held. Values already stored flat are left as they are.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.core.utils.datetime import to_aware_utc
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.knowledge.entity_type_definitions import TEMPORAL_DECISION_ADVICE
from backend.modules.ontology.geo.history_placement import place_entities_from_history
from backend.modules.ontology.property_writes.schema import WriteSchema
from backend.modules.ontology.property_writes.values import (
    PropertyWriteError,
    coerce_property_value,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.valid_time import parse_valid_time_cell
from backend.modules.ontology.timeseries.native_shadow import apply_native_shadows, shadowed_names
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
    normalize_observation_value,
)

#: Same bound as one call to the observations operation.
MAX_DATED_VALUES_PER_WRITE = 400
DATED_VALUE_KEYS = frozenset({"value", "valid_from", "valid_to", "observed_at", "evidence"})
OBSERVATIONS_OPERATION = "insert_entity_timeseries_observations"
STORED_AS_OBSERVATIONS = "timeseries_observations"


@dataclass(frozen=True)
class DatedValue:
    value: Any
    valid_from: datetime
    valid_to: datetime | None
    observed_at: datetime | None
    evidence: str | None


@dataclass(frozen=True)
class PropertyWritePlan:
    """One write's properties, checked and separated by where they will be stored."""

    flat: dict[str, Any]
    dated: dict[str, list[DatedValue]] = field(default_factory=dict)
    value_types: dict[str, str] = field(default_factory=dict)

    @property
    def dated_count(self) -> int:
        return sum(len(values) for values in self.dated.values())


@dataclass(frozen=True)
class WriteContext:
    """Who is writing, so a refusal can name the exact alternative.

    ``entity_id`` is ``None`` on a create. ``agent_observation_tool`` names the
    in-app agent's observation write when the caller is that agent, in place
    of the public operation. ``allow_dated`` is false where the surface takes
    one scalar per item and its own observation group carries dated values.

    ``current`` is the property bag of the entity being edited (``None`` on a
    create), and ``corrects`` names the properties whose new value fixes a
    mistake rather than records a change.
    """

    entity_type: str
    project_id: uuid.UUID
    entity_id: uuid.UUID | None = None
    agent_observation_tool: str | None = None
    allow_dated: bool = True
    current: Mapping[str, Any] | None = None
    corrects: frozenset[str] = frozenset()


def prepare_property_write(
    properties: Mapping[str, Any] | None,
    schema: WriteSchema | None,
    *,
    context: WriteContext,
) -> PropertyWritePlan:
    """Check and normalize ``properties`` against ``schema``; nothing is written.

    ``None`` for a property passes through as flat: it clears a value, which
    for a temporal property removes one stored flat before the property became
    temporal, and overwrites no history. Raises :class:`PropertyWriteError`.
    """

    if schema is None:
        return PropertyWritePlan(flat=dict(properties or {}))
    flat: dict[str, Any] = {}
    dated: dict[str, list[DatedValue]] = {}
    value_types: dict[str, str] = {}
    for raw_key, raw_value in (properties or {}).items():
        name = str(raw_key).strip()
        definition = schema.definition(name)
        if definition is None:
            # Lodge's own keys (``_native_shadows``, ``_tabular``) are never a
            # writer's, however the record came to hold them.
            if name.startswith("_") or name not in (context.current or {}):
                raise PropertyWriteError(undeclared_refusal(name, schema))
            flat[raw_key] = _checked_flat(name, raw_value, context)
            continue
        value_type = schema.time_varying(name)
        if raw_value is None or value_type is None:
            flat[raw_key] = _checked_flat(name, schema.coerce(name, raw_value), context)
            continue
        entries = dated_entries(raw_value)
        if entries is None or not context.allow_dated:
            raise PropertyWriteError(
                flat_value_refusal(
                    name,
                    raw_value,
                    value_type=value_type,
                    context=context,
                    declared_temporal=name in schema.temporal,
                )
            )
        dated[name] = [
            _parse_dated(
                entry,
                name=name,
                definition=definition,
                value_type=value_type,
                entity_type=schema.entity_type,
                index=index,
            )
            for index, entry in enumerate(entries)
        ]
        value_types[name] = value_type
    plan = PropertyWritePlan(flat=flat, dated=dated, value_types=value_types)
    if plan.dated_count > MAX_DATED_VALUES_PER_WRITE:
        raise PropertyWriteError(
            f"{plan.dated_count} dated values in one write; at most "
            f"{MAX_DATED_VALUES_PER_WRITE} are accepted. Split the history across "
            f"several writes or use the {OBSERVATIONS_OPERATION} operation."
        )
    return plan


def kept_shadow_clears(properties: Mapping[str, Any], entity: Entity) -> tuple[str, ...]:
    """The clears in ``properties`` the overrides writer keeps: ``entity``'s history shadows."""

    shadowed = shadowed_names(entity)
    return tuple(
        sorted(
            str(key).strip()
            for key, value in properties.items()
            if value is None and str(key).strip() in shadowed
        )
    )


def kept_shadow_message(name: str) -> str:
    return (
        f"{name!r} shows the latest value of its dated history, so clearing it was not "
        "applied: the history still holds that value. To record that it stopped holding, "
        f'write it dated with an end, {{"{name}": {{"value": <the value>, "valid_from": '
        '"<when it began>", "valid_to": "<when it ended>"}}, or delete the observation '
        "that is wrong (delete_entity_timeseries_observation)."
    )


def refuse_research_time(
    name: str, valid_from: datetime | None, observed_at: datetime | None
) -> None:
    """Refuse a dated value whose ``valid_from`` is the instant its source was read.

    ``valid_from`` is when the fact began to hold; ``observed_at`` is when the
    source reported it. The same instant in both records the research, not the
    fact. A point reading that holds only at the moment it was taken omits
    ``valid_from``.
    """

    if valid_from is None or observed_at is None:
        return
    if to_aware_utc(valid_from) != to_aware_utc(observed_at):
        return
    raise PropertyWriteError(
        f"valid_from for {name!r} is the same instant as observed_at, the time the source "
        "was read, so it records the research rather than the fact and is refused. "
        "valid_from is when the fact began to hold in the world: the date someone started "
        "a job, moved, or began a term. Take it from the source or research it; if neither "
        "gives a start date, ask the user. A point reading that holds only at the moment it "
        "was taken omits valid_from."
    )


def undeclared_refusal(name: str, schema: WriteSchema) -> str:
    """The refusal for a property the entity type does not declare."""

    declared = ", ".join(sorted(schema.properties)) or "none"
    return (
        f"Property {name!r} is not declared on entity type {schema.entity_type!r} "
        f"(declared: {declared}). Add it to the type first (update_entity_type) and set "
        f"{TEMPORAL_DECISION_ADVICE} Or leave it out of the write."
    )


def _checked_flat(name: str, value: Any, context: WriteContext) -> Any:
    """``value``, unless it would silently replace a different one (refused)."""

    if value is not None and name not in context.corrects:
        replaced = replaced_value(context.current, name, value)
        if replaced is not None:
            raise PropertyWriteError(overwrite_refusal(name, value, context=context))
    return value


def replaced_value(current: Mapping[str, Any] | None, name: str, value: Any) -> Any:
    """The different value ``value`` would replace on the entity, or ``None``.

    Differences of case and surrounding space are the same value retyped,
    not a replacement.
    """

    if not current:
        return None
    existing = current.get(name)
    if existing is None or existing == "" or existing == [] or existing == {}:
        return None
    return None if same_value(existing, value) else existing


def same_value(left: Any, right: Any) -> bool:
    """Whether two values are the same, ignoring case and surrounding space in text."""

    # Equal values of one non-text type are the same without serializing
    # both: a route plan object can run to hundreds of kilobytes.
    if type(left) is type(right) and not isinstance(left, str) and left == right:
        return True
    return _comparable(left) == _comparable(right)


def _comparable(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    return json.dumps(value, sort_keys=True, default=str)


def overwrite_refusal(name: str, value: Any, *, context: WriteContext) -> str:
    """Why a flat value may not silently replace a different one, and the two ways on.

    The value being replaced is not quoted: this check runs before the
    per-property marking check, and a caller not cleared for the property
    must not read it back from a refusal.
    """

    lead = (
        f"{name!r} on this {context.entity_type!r} already holds a different value; writing "
        f"{_quoted(value)} would replace it and lose it. Say which it is. "
    )
    if context.agent_observation_tool:
        return lead + (
            "If the old value was a mistake, repeat the patch with 'correction': true. If the "
            f"fact changed over time, keep both: make {name!r} temporal on "
            f"{context.entity_type!r} and write the new value dated with "
            f"{context.agent_observation_tool}, valid_from when it changed. "
            "Never guess the date: take it from the source, or ask the user."
        )
    return lead + (
        f"If the old value was a mistake, repeat the write with {name!r} in 'corrects'. "
        "If the fact changed over time, record the change instead, which keeps both: "
        "record_entity_property_change (POST /api/ontology/entities/{entity_id}/properties/"
        f"{name}/changes) with the new value and changed_on, when it began. "
        "Never guess the date: take it from the source, or ask the user."
    )


def _quoted(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return repr(text if len(text) <= 120 else text[:117] + "...")


def dated_entries(raw: Any) -> list[dict[str, Any]] | None:
    """The dated entries in ``raw``, or ``None`` when it is a flat value."""

    if isinstance(raw, dict) and "value" in raw:
        return [raw]
    if isinstance(raw, list) and raw and all(isinstance(e, dict) and "value" in e for e in raw):
        return list(raw)
    return None


def _parse_dated(
    entry: dict[str, Any],
    *,
    name: str,
    definition: Mapping[str, Any],
    value_type: str,
    entity_type: str,
    index: int,
) -> DatedValue:
    label = f"{name}[{index}]"
    unknown = sorted(set(entry) - DATED_VALUE_KEYS)
    if unknown:
        raise PropertyWriteError(
            f"Dated value {label} has unknown key(s) {unknown!r}; allowed keys are "
            f"{sorted(DATED_VALUE_KEYS)!r}."
        )
    if entry.get("valid_from") in (None, ""):
        raise PropertyWriteError(
            f"Dated value {label} has no valid_from. Property {name!r} is time-varying, "
            "so every value needs the date it began to hold. Use the date the source "
            "gives; if the source gives none, ask the user rather than guessing."
        )
    valid_from = parse_instant(entry["valid_from"], edge="from", label=f"{label}.valid_from")
    valid_to = parse_instant(entry.get("valid_to"), edge="to", label=f"{label}.valid_to")
    observed_at = parse_instant(entry.get("observed_at"), edge="from", label=f"{label}.observed_at")
    if valid_from is None:
        raise PropertyWriteError(f"Dated value {label} has an empty valid_from.")
    if valid_to is not None and valid_from > valid_to:
        raise PropertyWriteError(f"Dated value {label}: valid_from is after valid_to.")
    refuse_research_time(name, valid_from, observed_at)
    evidence = entry.get("evidence")
    if evidence is not None and (
        not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000
    ):
        raise PropertyWriteError(
            f"Dated value {label}: evidence must be non-empty text of at most 4000 characters."
        )
    value = coerce_property_value(name, definition, entry["value"], entity_type=entity_type)
    try:
        value = normalize_observation_value(value, value_type)
    except ValueError as exc:
        raise PropertyWriteError(f"Dated value {label}: {exc}.") from exc
    return DatedValue(
        value=value,
        valid_from=valid_from,
        valid_to=valid_to,
        observed_at=observed_at,
        evidence=evidence.strip() if isinstance(evidence, str) else None,
    )


def parse_instant(raw: Any, *, edge: Literal["from", "to"], label: str) -> datetime | None:
    try:
        return parse_valid_time_cell(raw, edge=edge, label=label)
    except RowDataError as exc:
        raise PropertyWriteError(str(exc)) from exc


def flat_value_refusal(
    name: str,
    value: Any,
    *,
    value_type: str,
    context: WriteContext,
    declared_temporal: bool = True,
) -> str:
    """The 422 message for a flat value sent to a time-varying property.

    ``declared_temporal`` is false when the type does not mark the property
    temporal but the project already records it as dated history.
    """

    shown = json.dumps(value, default=str)
    if declared_temporal:
        lead = (
            f"Property {name!r} on entity type {context.entity_type!r} is time-varying "
            "(marked temporal on the type), so a flat value would overwrite its history "
            "and is refused."
        )
    else:
        lead = (
            f"Property {name!r} on entity type {context.entity_type!r} is time-varying: "
            f"this project already records it as dated history on {context.entity_type!r} "
            "entities, and the value an entity shows is the latest point of that history. "
            "A flat value would contradict the history, so it is refused. Declare the "
            f"property with 'temporal': true on {context.entity_type!r} (update_entity_type) "
            "so the type says so."
        )
    dated_form = (
        f' Send it dated instead: "properties": {{"{name}": {{"value": {shown}, '
        '"valid_from": "<ISO date it began to hold>", "valid_to": "<ISO date it '
        'stopped holding; omit if it still holds>"}}, or a list of these for several '
        "periods."
    )
    if context.agent_observation_tool is not None:
        entity = str(context.entity_id) if context.entity_id else "<entity_id>"
        alternative = (
            f" Or write it with {context.agent_observation_tool}: "
            f'{{"entity_id": "{entity}", "property_name": "{name}", "value": {shown}, '
            f'"value_type": "{value_type}", "valid_from": "<ISO date>", '
            '"observed_at": "<when the source reported it>", "evidence": "<source>"}.'
        )
    else:
        entity = str(context.entity_id) if context.entity_id else "{entity_id}"
        after = "" if context.entity_id else " after creating the entity"
        alternative = (
            f" Or append it{after} with the {OBSERVATIONS_OPERATION} operation: POST "
            f"/api/ontology/entities/{entity}/timeseries/{name}/observations with "
            f'{{"project_id": "{context.project_id}", "observations": [{{"observed_at": '
            f'"<when the source reported it>", "valid_from": "<ISO date it began to '
            f'hold>", "value": {shown}, "value_type": "{value_type}", "evidence": '
            '"<where this came from>"}]}.'
        )
    closing = (
        " Use the dates the source gives; if it gives none, ask the user rather than guessing."
    )
    return lead + (dated_form if context.allow_dated else "") + alternative + closing


def write_dated_values(
    session: Session,
    *,
    entity: Entity,
    split: PropertyWritePlan,
    actor_id: uuid.UUID | None,
    surface: str,
    refresh: bool = True,
) -> list[dict[str, Any]]:
    """Store ``split.dated`` as observations of ``entity``; one report row per value.

    The caller has already authorized the write and, inside a branch, forked
    the entity: rows land at the entity's own branch scope. A value already
    recorded with the same interval, value and evidence is reported with
    ``created: false`` rather than duplicated, so a retried write is safe.

    ``refresh=False`` leaves the series' latest-value shadow and map placement
    to the caller, which a batch writer runs once with
    :func:`refresh_after_dated_writes` for every entity it wrote.
    """

    if not split.dated:
        return []
    existing = _existing_observations(session, entity=entity, split=split)
    recorded_at = utcnow()
    default_evidence = f"Dated value written through {surface}."
    value_type_cache: dict[tuple[uuid.UUID, str], str] = {}
    reports: list[dict[str, Any]] = []
    created_any = False
    for name, values in split.dated.items():
        for dated in values:
            evidence = dated.evidence or default_evidence
            key = _content_key(name, dated.valid_from, dated.valid_to, dated.value, evidence)
            # An explicit source observation time is part of the supplied fact.
            # Only server-default recording times are ignored for retries.
            if dated.observed_at is not None:
                key += (dated.observed_at.timestamp(),)
            match = existing.get(key)
            if match is None:
                match, created = insert_entity_timeseries_observation(
                    session,
                    entity=entity,
                    property_name=name,
                    observed_at=dated.observed_at or recorded_at,
                    value=dated.value,
                    value_type=split.value_types[name],
                    evidence=evidence,
                    actor_id=actor_id,
                    valid_from=dated.valid_from,
                    valid_to=dated.valid_to,
                    value_type_cache=value_type_cache,
                )
                created_any = created_any or created
                existing[key] = match
                existing.setdefault(
                    _content_key(name, dated.valid_from, dated.valid_to, dated.value, evidence),
                    match,
                )
            else:
                created = False
            reports.append(_report(name, match, created=created))
    if created_any and refresh:
        refresh_after_dated_writes(session, [entity], property_names=split.dated)
    return reports


def refresh_after_dated_writes(
    session: Session, entities: list[Entity], *, property_names: Iterable[str]
) -> None:
    """Bring each series' latest-value shadow and the map up to date, in one pass."""

    names = sorted(set(property_names))
    if not entities or not names:
        return
    apply_native_shadows(session, entities, property_names=names)
    place_entities_from_history(session, entities, property_names=names)


def storage_report(split: PropertyWritePlan, observations: list[dict[str, Any]]) -> dict[str, Any]:
    """What a write stored where, for the write response."""

    return {
        "properties": sorted(str(key) for key in split.flat),
        STORED_AS_OBSERVATIONS: observations,
    }


def _existing_observations(
    session: Session, *, entity: Entity, split: PropertyWritePlan
) -> dict[tuple[Any, ...], EntityTimeSeriesObservation]:
    """Observations of these properties already recorded at these start dates.

    Narrowed by entity, property and ``valid_from`` so it reads a handful of
    rows however long the entity's history is.
    """

    starts = {dated.valid_from for values in split.dated.values() for dated in values}
    rows = session.scalars(
        select(EntityTimeSeriesObservation)
        .where(col(EntityTimeSeriesObservation.entity_id) == entity.id)
        .where(col(EntityTimeSeriesObservation.property_name).in_(list(split.dated)))
        .where(col(EntityTimeSeriesObservation.valid_from).in_(starts))
    ).all()
    found: dict[tuple[Any, ...], EntityTimeSeriesObservation] = {}
    for row in rows:
        if row.valid_from is None:
            continue
        key = _content_key(row.property_name, row.valid_from, row.valid_to, row.value, row.evidence)
        found.setdefault(key, row)
        found.setdefault(key + (row.observed_at.timestamp(),), row)
    return found


def _content_key(
    name: str, valid_from: datetime, valid_to: datetime | None, value: Any, evidence: str
) -> tuple[Any, ...]:
    return (
        name,
        valid_from.timestamp(),
        valid_to.timestamp() if valid_to is not None else None,
        json.dumps(value, sort_keys=True, default=str),
        evidence,
    )


def _report(
    name: str, observation: EntityTimeSeriesObservation, *, created: bool
) -> dict[str, Any]:
    return {
        "property_name": name,
        "observation_id": str(observation.id),
        "value": observation.value,
        "valid_from": observation.valid_from.isoformat() if observation.valid_from else None,
        "valid_to": observation.valid_to.isoformat() if observation.valid_to else None,
        "observed_at": observation.observed_at.isoformat(),
        "created": created,
    }


__all__ = [
    "MAX_DATED_VALUES_PER_WRITE",
    "OBSERVATIONS_OPERATION",
    "PropertyWritePlan",
    "PropertyWriteError",
    "WriteContext",
    "dated_entries",
    "prepare_property_write",
    "kept_shadow_clears",
    "kept_shadow_message",
    "refuse_research_time",
    "refresh_after_dated_writes",
    "storage_report",
    "write_dated_values",
]
