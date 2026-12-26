"""Keep a Lodge edit of a source-backed value until the source agrees or really changes.

Materialization merges the source's values over ``Entity.properties``. An edit
made in Lodge, dated or flat, would be undone by the next run that still
carries the value the source held before the edit: a run over an older
snapshot, a run before the next sync, or any run when the edit could not be
written to the source. So an edit of a source-backed property leaves a hold
in ``Entity.properties["_source_held"]``, keyed by property and mapping.
Seal the snapshot because readers of the record may lack access to that field.
Merges defer held properties to reconciliation so stale snapshots cannot
overwrite edits. After the merge, reconciliation compares each mapping's value:

- the Lodge value: the source caught up, the hold is released;
- the baseline: nothing changed, the Lodge value stays;
- anything else: the source changed after the edit. When the edit reached the
  source, or the mapping refuses conflicting edits, the source's newer value
  wins: it becomes the value (a time-varying property records it as a new
  point of its history, after the Lodge edit) and the hold is released. When
  the edit never reached the source and the mapping lets Lodge edits win, the
  Lodge value stays, the new source value becomes the baseline, and the
  difference is recorded for a retry.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Iterable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.source_writeback.settings import (
    CONFLICT_REFUSE,
    parse_settings,
    same_value,
    value_key,
)

HOLD_KEY = "_source_held"

#: ``staged.properties`` without held properties, which are settled after the merge.
HELD_OUT_STAGED_SQL = f"""(CAST(staged.properties AS jsonb) - ARRAY(
    SELECT held.key
    FROM jsonb_each(CASE
        WHEN jsonb_typeof(CAST(entity.properties AS jsonb) -> '{HOLD_KEY}') = 'object'
        THEN CAST(entity.properties AS jsonb) -> '{HOLD_KEY}' ELSE '{{}}'::jsonb END) AS held
    WHERE jsonb_typeof(held.value) = 'object'
      AND CAST(staged.properties AS jsonb) ? held.key
))"""


def holds_of(properties: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    raw = (properties or {}).get(HOLD_KEY)
    if not isinstance(raw, dict):
        return {}
    return {name: hold for name, hold in raw.items() if isinstance(hold, dict)}


def snapshot(holds: dict[str, dict[str, Any]], name: str, mapping_id: uuid.UUID) -> dict[str, Any]:
    token = holds.get(name, {}).get(str(mapping_id))
    if not isinstance(token, str):
        return {}
    data = json.loads(decrypt_string(token))
    if data["property"] != name or data["mapping_id"] != str(mapping_id):
        raise ValueError("Source snapshot does not belong to this field and mapping")
    return dict(data)


def held_out(previous: dict[str, Any] | None, staged: dict[str, Any]) -> dict[str, Any]:
    """Reconciliation applies the incoming value once its mapping's snapshot is checked."""
    holds = holds_of(previous)
    return {name: value for name, value in staged.items() if name not in holds} if holds else staged


def _store(
    holds: dict[str, dict[str, Any]], name: str, mapping_id: uuid.UUID, hold: dict[str, Any] | None
) -> None:
    by_mapping = dict(holds.get(name, {}))
    if hold is None:
        by_mapping.pop(str(mapping_id), None)
    else:
        payload = {**hold, "property": name, "mapping_id": str(mapping_id)}
        by_mapping[str(mapping_id)] = encrypt_string(json.dumps(payload, default=str))
    if by_mapping:
        holds[name] = by_mapping
    else:
        holds.pop(name, None)


def set_hold(
    entity: Entity,
    name: str,
    *,
    baseline: Any,
    value: Any,
    written: bool,
    mapping_id: uuid.UUID,
    value_type: str | None,
) -> None:
    properties = dict(entity.properties or {})
    holds = dict(holds_of(properties))
    if same_value(baseline, value):
        _store(holds, name, mapping_id, None)
    else:
        _store(
            holds,
            name,
            mapping_id,
            {
                "baseline": baseline,
                "value": value,
                "written": written,
                "value_type": value_type,
                "held_at": utcnow().isoformat(),
            },
        )
    if holds:
        properties[HOLD_KEY] = holds
    else:
        properties.pop(HOLD_KEY, None)
    if properties != (entity.properties or {}):
        entity.properties = properties


def _mapped_columns(mapping: TabularOntologyMapping) -> dict[str, str]:
    return {
        str(item["property"]): str(item["column"])
        for item in (mapping.mapping_config or {}).get("property_mappings") or []
        if isinstance(item, dict) and item.get("property") and item.get("column")
    }


def _incoming(
    session: Session, mapping: TabularOntologyMapping, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    rows = session.exec(
        select(EntityTabularContribution.entity_id, EntityTabularContribution.source_columns).where(
            col(EntityTabularContribution.entity_id).in_(entity_ids),
            EntityTabularContribution.mapping_id == mapping.id,
            col(EntityTabularContribution.relationship_id).is_(None),
            col(EntityTabularContribution.error).is_(None),
            branch_scope_clause(EntityTabularContribution),
        )
    ).all()
    return {entity_id: dict(columns or {}) for entity_id, columns in rows if entity_id is not None}


def _drop_owned_values(session: Session, entity: Entity, name: str) -> None:
    """The source's newer value replaces a flat Lodge edit: drop it from the owning layers."""
    profile = session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity.id)
    ).first()
    if profile is None:
        return
    for attribute in ("action_writeback", "user_overrides"):
        layer = dict(getattr(profile, attribute) or {})
        properties = dict(layer.get("properties") or {})
        if name in properties:
            properties.pop(name)
            layer["properties"] = properties
            setattr(profile, attribute, layer)
            session.add(profile)


def _record_source_change(
    session: Session, entity: Entity, name: str, hold: dict[str, Any], incoming: Any
) -> None:
    from backend.modules.ontology.property_writes.write_plan import refresh_after_dated_writes
    from backend.modules.ontology.timeseries.observations import (
        insert_entity_timeseries_observation,
    )

    now = utcnow()
    insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name=name,
        observed_at=now,
        valid_from=now,
        value=incoming,
        value_type=str(hold["value_type"]),
        evidence=(
            f"The source changed to {value_key(incoming)!r} after Lodge's edit to "
            f"{value_key(hold.get('value'))!r}; the source's newer value is kept."
        ),
        actor_id=None,
        idempotency_key=f"source-hold:{entity.id}:{name}:{value_key(incoming)}:{hold.get('held_at')}",
    )
    refresh_after_dated_writes(session, [entity], property_names=[name])


def _record_divergence(
    session: Session,
    entity: Entity,
    mapping: TabularOntologyMapping,
    name: str,
    hold: dict[str, Any],
    incoming: Any,
) -> None:
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.models.tables.source_writebacks import STATUS_NOT_WRITTEN
    from backend.modules.ontology.source_writeback import ledger

    ledger.record(
        ledger.Attempt(
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            project_branch_id=current_project_branch_id(),
            entity_id=entity.id,
            property_name=name,
            mapping_id=mapping.id,
            operation_run_id=None,
            actor_id=None,
        ),
        status=STATUS_NOT_WRITTEN,
        reason=(
            "The source changed after this edit was made in Lodge, and the edit never reached "
            "the source. The mapping lets Lodge edits win, so Lodge keeps its value."
        ),
        lodge_value=hold.get("value"),
        source_current_value=incoming,
        session=session,
    )


def reconcile_holds(
    session: Session, *, mapping: TabularOntologyMapping, entity_ids: Iterable[uuid.UUID]
) -> list[uuid.UUID]:
    """Settle holds on ``mapping``'s properties after it merged source values; ids changed."""
    columns = _mapped_columns(mapping)
    ids = list(entity_ids)
    if not columns or not ids:
        return []
    entities = list(
        session.scalars(
            select(Entity)
            .where(col(Entity.id).in_(ids), text(f"(entities.properties::jsonb) ? '{HOLD_KEY}'"))
            .execution_options(populate_existing=True)
        )
    )
    if not entities:
        return []
    settings = parse_settings(mapping.source_writeback)
    incoming_by_entity = _incoming(session, mapping, [entity.id for entity in entities])
    changed: list[uuid.UUID] = []
    for entity in entities:
        incoming_row = incoming_by_entity.get(entity.id)
        if incoming_row is None:
            continue
        holds = holds_of(entity.properties)
        properties = dict(entity.properties or {})
        dated: list[tuple[str, dict[str, Any], Any]] = []
        for name in list(holds):
            hold = snapshot(holds, name, mapping.id)
            if not hold:
                continue
            column = columns.get(name)
            if column is None or column not in incoming_row:
                continue
            incoming = incoming_row[column]
            if same_value(incoming, hold.get("value")):
                _store(holds, name, mapping.id, None)
                properties[name] = incoming
            elif same_value(incoming, hold.get("baseline")):
                properties[name] = hold.get("value")
            elif hold.get("written") or settings.conflict == CONFLICT_REFUSE:
                # The Lodge edit is over, so no other mapping may put it back.
                holds.pop(name, None)
                properties[name] = incoming
                if hold.get("value_type"):
                    dated.append((name, hold, incoming))
                else:
                    _drop_owned_values(session, entity, name)
            else:
                properties[name] = hold.get("value")
                _store(holds, name, mapping.id, {**hold, "baseline": incoming})
                _record_divergence(session, entity, mapping, name, hold, incoming)
        if holds:
            properties[HOLD_KEY] = holds
        else:
            properties.pop(HOLD_KEY, None)
        if properties != (entity.properties or {}):
            entity.properties = properties
            session.add(entity)
            changed.append(entity.id)
        session.flush()
        for name, hold, incoming in dated:
            _record_source_change(session, entity, name, hold, incoming)
            if entity.id not in changed:
                changed.append(entity.id)
    session.flush()
    return changed


__all__ = [
    "HELD_OUT_STAGED_SQL",
    "HOLD_KEY",
    "held_out",
    "holds_of",
    "reconcile_holds",
    "set_hold",
    "snapshot",
]
