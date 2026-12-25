"""The history of one entity property value, from what Lodge keeps.

Each kind of change keeps a different amount:

* a dated value (``entity_timeseries_observations``) keeps every value with
  the time it held and the note it was recorded with;
* a resolution merge (``entity_merge_history``) keeps both records' values
  before and the survivor's after;
* a value read from a table keeps the table's versions, so the value before
  is the cell in an earlier version (``source_versions``);
* a manual edit or an action overwriting a flat value keeps who and when, and
  only a fingerprint of the value it replaced; the answer says the earlier
  value is not kept rather than inventing one. An action that replaced a hand
  edit keeps that edit's value, and one a hand edit kept out says so.

Every read runs on the caller's governed connection, so row-level security
already hides records, dated values and provenance the caller cannot read.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ontology.provenance.values import value_fingerprint
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.ontology_operations import (
    OntologyObjectStateTransition,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.hand_edits import HAND_EDIT, not_applied_message
from backend.modules.ontology.value_history.branch_lineage import (
    Lineage,
    inherited,
    lineage,
    unhooked,
)
from backend.modules.ontology.value_history.causes import Causes, MappingRuns, Viewer, people, utc
from backend.modules.ontology.value_history.record_lifecycle import lifecycle_events
from backend.modules.ontology.value_history.source_versions import (
    decode_cursor,
    encode_cursor,
    scan_sources,
)

#: The most dated values, merges, edits or actions one answer lists per kind.
#: More is reported as ``truncated`` with the count, never dropped silently.
MAX_RECORDED = 2000


def _value_of(snapshot: Any, name: str) -> tuple[bool, Any]:
    properties = snapshot.get("properties") if isinstance(snapshot, dict) else None
    if not isinstance(properties, dict) or name not in properties:
        return False, None
    return True, properties[name]


def _event(at: datetime | None, kind: str, **fields: Any) -> dict[str, Any]:
    return {
        "at": utc(at),
        "kind": kind,
        "value": None,
        "value_known": False,
        "previous_value": None,
        "previous_known": False,
        "cause": None,
        "source": None,
        "note": None,
        **fields,
    }


class _Counts:
    def __init__(self) -> None:
        self.truncated: dict[str, int] = {}

    def capped(self, kind: str, total: int) -> None:
        if total > MAX_RECORDED:
            self.truncated[kind] = total


def _dated(
    session: Session, viewer: Viewer, record: Lineage, name: str, counts: _Counts
) -> list[dict]:
    Obs = EntityTimeSeriesObservation
    where = (
        col(Obs.entity_id).in_(record.ids),
        col(Obs.property_name) == name,
        inherited(Obs, record_column=Obs.entity_id, time_column=Obs.created_at, record=record),
    )
    counts.capped(
        "dated",
        session.exec(unhooked(select(func.count()).select_from(Obs).where(*where))).one(),
    )
    rows = session.exec(
        unhooked(
            select(Obs)
            .where(*where)
            .order_by(func.coalesce(Obs.valid_from, Obs.observed_at).desc(), col(Obs.id).desc())
            .limit(MAX_RECORDED)
        )
    ).all()
    named = people(session, viewer, [row.actor_id for row in rows])
    return [
        _event(
            row.valid_from or row.observed_at,
            "dated",
            value=row.value,
            value_known=True,
            valid_from=utc(row.valid_from),
            valid_to=utc(row.valid_to),
            recorded_at=utc(row.created_at),
            note=row.evidence,
            cause={"kind": "dated_value", "by": named.get(row.actor_id) if row.actor_id else None},
        )
        for row in rows
    ]


def _merges(
    session: Session, viewer: Viewer, record: Lineage, name: str, counts: _Counts
) -> list[dict]:
    Merge = EntityMergeHistory
    where = (
        col(Merge.keeper_entity_id).in_(record.ids),
        inherited(
            Merge, record_column=Merge.keeper_entity_id, time_column=Merge.merged_at, record=record
        ),
    )
    counts.capped(
        "merge",
        session.exec(unhooked(select(func.count()).select_from(Merge).where(*where))).one(),
    )
    rows = session.exec(
        unhooked(
            select(Merge).where(*where).order_by(col(Merge.merged_at).desc()).limit(MAX_RECORDED)
        )
    ).all()
    retired_seen = viewer.sees(session, [(AssetKind.ENTITY, row.retired_entity_id) for row in rows])
    named = people(session, viewer, [row.merged_by for row in rows])
    events = []
    for row in rows:
        before_known, before = _value_of(row.keeper_entity_snapshot_before, name)
        after_known, after = _value_of(row.keeper_entity_snapshot_after, name)
        shown = (AssetKind.ENTITY, row.retired_entity_id) in retired_seen
        retired_known, retired_value = (
            _value_of(row.retired_entity_snapshot_before, name) if shown else (False, None)
        )
        snapshot = (
            row.retired_entity_snapshot_before
            if isinstance(row.retired_entity_snapshot_before, dict)
            else {}
        )
        events.append(
            _event(
                row.merged_at,
                "merge",
                value=after,
                value_known=after_known,
                previous_value=before,
                previous_known=before_known,
                cause={
                    "kind": "merge",
                    "decision_id": str(row.decision_id) if row.decision_id else None,
                    "by": named.get(row.merged_by) if row.merged_by else None,
                    "merged_record": (
                        {
                            "id": str(row.retired_entity_id),
                            "name": snapshot.get("canonical_name"),
                            "value": retired_value,
                            "value_known": retired_known,
                        }
                        if shown
                        else None
                    ),
                },
            )
        )
    return events


def _operation_values(run: OntologyOperationRun, ids: set[str], name: str) -> tuple[bool, Any]:
    effects = (run.result or {}).get("graph_effects") if isinstance(run.result, dict) else None
    applied = effects.get("applied") if isinstance(effects, dict) else None
    for effect in applied or []:
        if not isinstance(effect, dict) or effect.get("entity_id") not in ids:
            continue
        properties = effect.get("properties")
        if isinstance(properties, dict) and name in properties:
            return True, properties[name]
    return False, None


def _replaced_value(run: OntologyOperationRun, ids: set[str], name: str) -> tuple[bool, Any]:
    """The hand edit the run replaced, which its result keeps for its own target."""
    replaced = run.result.get("replaced_hand_edits") if isinstance(run.result, dict) else None
    for edit in replaced or []:
        if edit["entity_id"] in ids and edit["property"] == name and "previous_value" in edit:
            return True, edit["previous_value"]
    return False, None


def _suppressed(row: OntologyPropertyProvenance) -> bool:
    return isinstance(row.emitter, dict) and row.emitter.get("suppressed_by_user_override") is True


def _writes(
    session: Session,
    viewer: Viewer,
    record: Lineage,
    name: str,
    current: tuple[bool, Any],
    counts: _Counts,
) -> list[dict]:
    """Manual edits and action writes, from their provenance rows."""

    Prov = OntologyPropertyProvenance
    where = (
        col(Prov.entity_id).in_(record.ids),
        col(Prov.property_name) == name,
        col(Prov.target_kind) == "entity_property",
        col(Prov.source_kind).in_([AssetKind.ENTITY.value, AssetKind.ONTOLOGY_OPERATION.value]),
        inherited(Prov, record_column=Prov.entity_id, time_column=Prov.created_at, record=record),
    )
    counts.capped(
        "edit",
        session.exec(unhooked(select(func.count()).select_from(Prov).where(*where))).one(),
    )
    rows = session.exec(
        unhooked(
            select(Prov).where(*where).order_by(col(Prov.created_at).desc()).limit(MAX_RECORDED)
        )
    ).all()
    run_ids = [
        row.source_id for row in rows if row.source_kind == AssetKind.ONTOLOGY_OPERATION.value
    ]
    runs = (
        {
            run.id: run
            for run in session.exec(
                unhooked(
                    select(OntologyOperationRun).where(
                        col(OntologyOperationRun.id).in_(run_ids), inherited(OntologyOperationRun)
                    )
                )
            ).all()
        }
        if run_ids
        else {}
    )
    types = (
        {
            definition.id: definition
            for definition in session.exec(
                select(OntologyOperationTypeDefinition).where(
                    col(OntologyOperationTypeDefinition.id).in_(
                        {run.operation_type_id for run in runs.values()}
                    )
                )
            ).all()
        }
        if runs
        else {}
    )
    actor_ids: list[uuid.UUID | None] = [run.executed_by for run in runs.values()]
    for row in rows:
        actor = (row.emitter or {}).get("actor_id") if isinstance(row.emitter, dict) else None
        actor_ids.append(_uuid(actor))
    named = people(session, viewer, actor_ids)
    current_known, current_value = current
    current_fingerprint = value_fingerprint(current_value) if current_known else None
    text_ids = {str(entity_id) for entity_id in record.ids}
    events = []
    newest = next((row.id for row in rows if not _suppressed(row)), None)
    for row in rows:
        emitter = row.emitter if isinstance(row.emitter, dict) else {}
        editor = _uuid(emitter.get("actor_id"))
        # The newest write still in force is the value shown now.
        in_force = (
            row.id == newest
            and row.status == "active"
            and row.value_fingerprint == current_fingerprint
        )
        if row.source_kind == AssetKind.ONTOLOGY_OPERATION.value:
            run = runs.get(row.source_id)
            known, value = _operation_values(run, text_ids, name) if run else (False, None)
            replaced, before = _replaced_value(run, text_ids, name) if run else (False, None)
            definition = types.get(run.operation_type_id) if run else None
            events.append(
                _event(
                    row.created_at,
                    "operation",
                    value=value if known else (current_value if in_force else None),
                    value_known=known or in_force,
                    previous_value=before,
                    previous_known=replaced,
                    note=not_applied_message(name, HAND_EDIT) if _suppressed(row) else None,
                    cause={
                        "kind": "operation",
                        "run_id": str(row.source_id),
                        "name": (definition.display_name or definition.name)
                        if definition
                        else None,
                        "by": named.get(run.executed_by) if run and run.executed_by else None,
                    },
                )
            )
            continue
        events.append(
            _event(
                row.created_at,
                "manual_edit",
                value=current_value if in_force else None,
                value_known=in_force,
                previous_known=False,
                cause={
                    "kind": "manual_edit",
                    "by": named.get(editor) if editor else None,
                    "replaced_value_kept": False,
                    "replaced_a_value": bool(emitter.get("previous_present")),
                },
            )
        )
    return events


def _states(session: Session, viewer: Viewer, record: Lineage, counts: _Counts) -> list[dict]:
    """The record's workflow state changes: each keeps both states, who and which action."""

    Move = OntologyObjectStateTransition
    where = (
        col(Move.entity_id).in_(record.ids),
        inherited(Move, record_column=Move.entity_id, time_column=Move.entered_at, record=record),
    )
    counts.capped(
        "state",
        session.exec(unhooked(select(func.count()).select_from(Move).where(*where))).one(),
    )
    rows = session.exec(
        unhooked(
            select(Move).where(*where).order_by(col(Move.entered_at).desc()).limit(MAX_RECORDED)
        )
    ).all()
    named = people(session, viewer, [row.actor_id for row in rows])
    return [
        _event(
            row.entered_at,
            "state",
            value=row.to_state,
            value_known=True,
            previous_value=row.from_state,
            previous_known=row.from_state is not None,
            cause={
                "kind": "operation" if row.operation_run_id else row.actor_kind,
                "run_id": str(row.operation_run_id) if row.operation_run_id else None,
                "name": None,
                "by": named.get(row.actor_id) if row.actor_id else None,
            },
        )
        for row in rows
    ]


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _first_row(session: Session, entity: Entity, record: Lineage) -> Entity:
    """The row the record began as: Main's, when this is a branch's working copy."""

    origin = record.origins.get(entity.id)
    if origin is None:
        return entity
    row = session.exec(
        unhooked(select(Entity).where(col(Entity.id) == origin, main_owned_clause(Entity)))
    ).first()
    return row or entity


def _created(session: Session, causes: Causes, entity: Entity) -> dict[str, Any]:
    created = utc(entity.created_at)
    cause: dict[str, Any] | None = None
    if entity.source_mapping_id is not None and created is not None:
        window = MappingRuns(session, [entity.source_mapping_id], created).at(
            entity.source_mapping_id, created
        )
        cause = causes.mapping_run(window) if window else None
    return _event(entity.created_at, "created", cause=cause)


def _lifecycle(
    session: Session, viewer: Viewer, causes: Causes, entity: Entity, record: Lineage
) -> list[dict]:
    """The record's removals and restores; a removal no person made is placed by its run."""

    moves = [
        move
        for moves in lifecycle_events(session, entity.project_id, record.ids, record).values()
        for move in moves
    ]
    named = people(session, viewer, [move.actor_id for move in moves])
    events = [
        _event(
            move.at,
            "removed" if move.removed else "restored",
            cause={
                "kind": "removed" if move.removed else "restored",
                "by": named.get(move.actor_id) if move.actor_id else None,
            },
        )
        for move in moves
    ]
    archived = utc(entity.archived_at)
    last = max(moves, key=lambda move: move.at) if moves else None
    if archived is not None and (last is None or not last.removed):
        window = (
            MappingRuns(session, [entity.source_mapping_id], archived).at(
                entity.source_mapping_id, archived
            )
            if entity.source_mapping_id
            else None
        )
        events.append(
            _event(
                archived,
                "removed",
                cause=causes.mapping_run(window)
                if window
                else {"kind": "unrecorded", "archived_reason": entity.archived_reason},
            )
        )
    return events


def entity_property_history(
    session: Session,
    viewer: Viewer,
    entity: Entity,
    component_ids: list[uuid.UUID],
    property_name: str,
    current: tuple[bool, Any],
    name: str | None,
    cursor: str | None,
    *,
    include_states: bool = False,
) -> dict[str, Any]:
    """One property's history, newest first.

    The first page carries everything Lodge records directly; later pages
    (``cursor``) continue the source-version scan only.
    """

    positions = decode_cursor(cursor)
    causes = Causes(session, viewer)
    counts = _Counts()
    record = lineage(session, "entity", entity.project_id, component_ids)
    events: list[dict[str, Any]] = []
    if not positions:
        events += _dated(session, viewer, record, property_name, counts)
        events += _merges(session, viewer, record, property_name, counts)
        events += _writes(session, viewer, record, property_name, current, counts)
        if include_states:
            events += _states(session, viewer, record, counts)
            events += _lifecycle(session, viewer, causes, entity, record)
        events.append(_created(session, causes, _first_row(session, entity, record)))
    scan = scan_sources(session, viewer, causes, record.ids, property_name, positions)
    events += scan.events
    events.sort(key=lambda event: (event["at"] is not None, event["at"]), reverse=True)
    known, value = current
    return {
        "target": {
            "kind": AssetKind.ENTITY.value,
            "id": str(entity.id),
            "property": property_name,
            "name": name,
        },
        "current": {"value": value, "known": known},
        "events": events,
        "sources": scan.sources,
        "next_cursor": encode_cursor(scan.resume),
        "truncated": counts.truncated,
        "withheld": scan.withheld,
    }


__all__ = ["MAX_RECORDED", "entity_property_history"]
