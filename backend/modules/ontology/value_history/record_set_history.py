"""How a set of records, such as the ones a count tile counts, changed over time.

An app computes a number from records it read now; the menu receives those
records. Lodge does not know the filter the app applied, but it knows, for
every record of the same types, when it was created and when it was archived,
and what did it: a mapping run (and what changed upstream of the source
version it read), a resolution merge, a person removing it, or an action.
Archived records keep their row, so membership at any past moment is exact.

The answer lists change batches newest first: the records that entered and
left, the cause, and how many records of these types there were after it.
Only records the reader can read now are counted or named.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_rows_by_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.modules.assets import AssetKind
from backend.modules.lineage.asset_names import load_asset_names
from backend.modules.ontology.record_rendering import render_entities
from backend.modules.ontology.value_history.branch_lineage import inherited, unhooked
from backend.modules.ontology.value_history.causes import Causes, MappingRuns, Viewer, people, utc
from backend.modules.ontology.value_history.record_lifecycle import LifecycleEvent
from backend.modules.ontology.value_history.set_membership import (
    CHUNK,
    MAX_POPULATION,
    Move,
    PopulationTooLarge,
    Row,
    lifecycles,
    moves,
    population,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

BATCHES_PER_PAGE = 25
RECORDS_PER_LIST = 50
_MAX_CURSOR = 512


Describe = Callable[[], dict[str, Any]]


class SetHistoryError(ValueError):
    """The request cannot be answered as asked (mixed projects, a bad cursor)."""


@dataclass
class _Batch:
    key: tuple
    at: datetime
    entered: list[uuid.UUID] = field(default_factory=list)
    left: list[uuid.UUID] = field(default_factory=list)
    describe: Callable[[], dict[str, Any]] | None = None


def _members(session: Session, ids: list[uuid.UUID]) -> list[Entity]:
    """The requested records in the selected scope; on a branch a Main id the
    branch forked answers with its working copy."""

    found: dict[uuid.UUID, Entity] = {}
    for start in range(0, len(ids), CHUNK):
        for row in visible_scoped_rows_by_id(session, Entity, ids[start : start + CHUNK]).values():
            found[row.id] = row
    return list(found.values())


def _merges(session: Session, retired: list[uuid.UUID]) -> dict[uuid.UUID, EntityMergeHistory]:
    merges: dict[uuid.UUID, EntityMergeHistory] = {}
    for start in range(0, len(retired), CHUNK):
        chunk = retired[start : start + CHUNK]
        for row in session.exec(
            unhooked(
                select(EntityMergeHistory).where(
                    col(EntityMergeHistory.retired_entity_id).in_(chunk),
                    inherited(EntityMergeHistory),
                )
            )
        ).all():
            merges[row.retired_entity_id] = row
    return merges


def _minute(moment: datetime) -> str:
    return moment.replace(second=0, microsecond=0).isoformat()


class _Grouper:
    """Places every entry and exit in the batch of what caused it."""

    def __init__(self, session: Session, viewer: Viewer, project_id: uuid.UUID, rows: list[Row]):
        self.session = session
        self.viewer = viewer
        self.causes = Causes(session, viewer)
        archived = [row.id for row in rows if row.archived_at is not None]
        earliest = min((row.created_at for row in rows), default=None)
        self.runs = MappingRuns(
            session, {row.mapping_id for row in rows if row.mapping_id}, earliest
        )
        self.merges = _merges(session, archived)
        self.removals = lifecycles(session, project_id, rows)
        self.batches: dict[tuple, _Batch] = {}

    def moves_of(self, row: Row) -> list[Move]:
        return moves(row, self.removals.get(row.id, []))

    def add(self, row: Row, move: Move) -> None:
        moment = move.at
        if move.event is not None:
            key, cause = self._by_person(move.event)
        elif move.entering:
            key, cause = self._entered(row, moment)
        else:
            key, cause = self._left(row, moment)
        batch = self.batches.get(key)
        if batch is None:
            batch = self.batches[key] = _Batch(key=key, at=moment, describe=cause)
        batch.at = max(batch.at, moment)
        (batch.entered if move.entering else batch.left).append(row.id)

    def _by_person(self, event: LifecycleEvent) -> tuple[tuple, Describe]:
        kind = "removed" if event.removed else "restored"
        actor = event.actor_id
        return (kind, actor, _minute(event.at)), lambda: {"kind": kind, "by": self._person(actor)}

    def _run(self, row: Row, moment: datetime) -> tuple[tuple, Describe] | None:
        window = self.runs.at(row.mapping_id, moment)
        if window is None:
            return None
        return ("run", window.run.id), lambda: self.causes.mapping_run(window)

    def _entered(self, row: Row, moment: datetime) -> tuple[tuple, Describe]:
        found = self._run(row, moment)
        if found:
            return found
        if row.source_kind and row.source_id:
            kind, source = row.source_kind, row.source_id
            return ("asset", kind, source), lambda: self._asset(kind, source)
        return ("unrecorded", "entered", _minute(moment)), lambda: {"kind": "unrecorded"}

    def _left(self, row: Row, moment: datetime) -> tuple[tuple, Describe]:
        merge = self.merges.get(row.id)
        if merge is not None:
            return ("merge", merge.decision_id or merge.id), lambda: self._merge(merge)
        found = self._run(row, moment)
        if found:
            return found
        reason = row.archived_reason
        return ("unrecorded", "left", _minute(moment)), lambda: {
            "kind": "unrecorded",
            "archived_reason": reason,
        }

    def _merge(self, merge: EntityMergeHistory) -> dict[str, Any]:
        keeper = merge.keeper_entity_id
        keeper_seen = keeper is not None and bool(
            self.viewer.sees(self.session, [(AssetKind.ENTITY, keeper)])
        )
        return {
            "kind": "merge",
            "decision_id": str(merge.decision_id) if merge.decision_id else None,
            "by": self._person(merge.merged_by),
            "keeper_id": str(keeper) if keeper_seen else None,
        }

    def _person(self, user_id: uuid.UUID | None) -> dict | None:
        if user_id is None:
            return None
        return people(self.session, self.viewer, [user_id]).get(user_id)

    def _asset(self, kind: str, asset_id: uuid.UUID) -> dict[str, Any]:
        try:
            asset_kind = AssetKind(kind)
        except ValueError:
            return {"kind": "asset", "asset_kind": kind, "id": None, "name": None}
        seen = self.viewer.sees(self.session, [(asset_kind, asset_id)])
        names = load_asset_names(self.session, list(seen)) if seen else {}
        return {
            "kind": "operation" if asset_kind is AssetKind.ONTOLOGY_OPERATION else "asset",
            "asset_kind": kind,
            "id": str(asset_id) if seen else None,
            "name": names.get((asset_kind, asset_id)),
        }


def decode_set_cursor(cursor: str | None) -> tuple[int, datetime | None]:
    if not cursor:
        return 0, None
    if len(cursor) > _MAX_CURSOR:
        raise SetHistoryError("The history cursor is not valid.")
    try:
        decoded = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        offset = int(decoded["offset"])
        as_of = datetime.fromisoformat(decoded["as_of"])
    except (binascii.Error, UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
        raise SetHistoryError("The history cursor is not valid.") from exc
    if offset < 0:
        raise SetHistoryError("The history cursor is not valid.")
    return offset, utc(as_of)


def _encode_set_cursor(offset: int, as_of: datetime) -> str:
    return base64.urlsafe_b64encode(
        json.dumps({"offset": offset, "as_of": as_of.isoformat()}).encode()
    ).decode()


def _names(
    session: Session, project_id: uuid.UUID, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, str | None]:
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return {}
    entities = session.exec(select(Entity).where(col(Entity.id).in_(wanted))).all()
    rendered = render_entities(session, project_id, entities)
    return {uuid.UUID(str(row["id"])): row.get("canonical_name") for row in rendered}


@dataclass(frozen=True)
class SetScope:
    project_id: uuid.UUID
    members: set[uuid.UUID]
    types: set[str]


def resolve_scope(session: Session, member_ids: list[uuid.UUID]) -> SetScope:
    """The readable inputs, their one project, types and branches."""

    members = _members(session, list(dict.fromkeys(member_ids)))
    projects = {entity.project_id for entity in members}
    if len(projects) > 1:
        raise SetHistoryError(
            "These records belong to more than one project; open each input's history."
        )
    if not members:
        raise LookupError("No record of this value is readable.")
    project_id = projects.pop()
    hidden = hidden_ids(session, project_id, AssetKind.ENTITY, [entity.id for entity in members])
    shown = [entity for entity in members if entity.id not in hidden]
    if not shown:
        raise LookupError("No record of this value is readable.")
    return SetScope(
        project_id=project_id,
        members={entity.id for entity in shown},
        types={entity.entity_type for entity in shown},
    )


def _readable_rows(session: Session, scope: SetScope, as_of: datetime) -> list[Row]:
    """The population the reader may read, as it stood by ``as_of``."""

    rows = population(session, scope.project_id, scope.types)
    hidden = hidden_ids(session, scope.project_id, AssetKind.ENTITY, [row.id for row in rows])
    return [row for row in rows if row.id not in hidden and row.created_at <= as_of]


def record_set_history(
    session: Session,
    viewer: Viewer,
    scope: SetScope,
    *,
    cursor: str | None,
    now: datetime,
) -> dict[str, Any]:
    offset, as_of = decode_set_cursor(cursor)
    as_of = as_of or now
    rows = _readable_rows(session, scope, as_of)
    grouper = _Grouper(session, viewer, scope.project_id, rows)
    live = 0
    for row in rows:
        moves = [move for move in grouper.moves_of(row) if move.at <= as_of]
        for move in moves:
            grouper.add(row, move)
        live += moves[-1].entering
    ordered = sorted(grouper.batches.values(), key=lambda batch: batch.at, reverse=True)
    count_after = live
    counted: list[tuple[_Batch, int]] = []
    for batch in ordered:
        counted.append((batch, count_after))
        count_after += len(batch.left) - len(batch.entered)
    page = counted[offset : offset + BATCHES_PER_PAGE]
    listed = [
        record_id
        for batch, _count in page
        for record_id in (batch.entered[:RECORDS_PER_LIST] + batch.left[:RECORDS_PER_LIST])
    ]
    names = _names(session, scope.project_id, listed)
    batches = [_batch_payload(batch, count, names, scope.members) for batch, count in page]
    more = offset + BATCHES_PER_PAGE < len(counted)
    return {
        "project_id": str(scope.project_id),
        "types": sorted(scope.types),
        "member_count": len(scope.members),
        "count_now": live,
        "as_of": as_of,
        "batches": batches,
        "next_cursor": _encode_set_cursor(offset + BATCHES_PER_PAGE, as_of) if more else None,
    }


def batch_key_text(key: tuple) -> str:
    return "|".join(str(part) for part in key)


def _batch_payload(
    batch: _Batch, count_after: int, names: dict[uuid.UUID, str | None], members: set[uuid.UUID]
) -> dict[str, Any]:
    def records(ids: list[uuid.UUID]) -> list[dict[str, Any]]:
        return [
            {
                "id": str(record_id),
                "name": names.get(record_id),
                "counted_now": record_id in members,
            }
            for record_id in ids[:RECORDS_PER_LIST]
        ]

    return {
        "key": batch_key_text(batch.key),
        "at": batch.at,
        "entered_count": len(batch.entered),
        "left_count": len(batch.left),
        "entered": records(batch.entered),
        "left": records(batch.left),
        "count_after": count_after,
        "count_before": count_after - len(batch.entered) + len(batch.left),
        "cause": batch.describe() if batch.describe else None,
    }


def batch_records(
    session: Session,
    viewer: Viewer,
    scope: SetScope,
    *,
    key: str,
    side: str,
    offset: int,
    as_of: datetime,
) -> dict[str, Any]:
    """One more page of the records that entered or left in one batch."""

    rows = _readable_rows(session, scope, as_of)
    grouper = _Grouper(session, viewer, scope.project_id, rows)
    for row in rows:
        for move in grouper.moves_of(row):
            if move.at <= as_of and move.entering == (side == "entered"):
                grouper.add(row, move)
    batch = next((b for b in grouper.batches.values() if batch_key_text(b.key) == key), None)
    if batch is None:
        raise LookupError("That change is not in this history.")
    ids = batch.entered if side == "entered" else batch.left
    chunk = ids[offset : offset + RECORDS_PER_LIST]
    names = _names(session, scope.project_id, chunk)
    return {
        "project_id": str(scope.project_id),
        "records": [
            {
                "id": str(record_id),
                "name": names.get(record_id),
                "counted_now": record_id in scope.members,
            }
            for record_id in chunk
        ],
        "total": len(ids),
        "next_offset": offset + RECORDS_PER_LIST if offset + RECORDS_PER_LIST < len(ids) else None,
    }


__all__ = [
    "MAX_POPULATION",
    "PopulationTooLarge",
    "SetHistoryError",
    "SetScope",
    "batch_records",
    "decode_set_cursor",
    "record_set_history",
    "resolve_scope",
]
