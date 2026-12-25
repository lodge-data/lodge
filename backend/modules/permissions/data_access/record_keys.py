"""Name the keys a rule makes from record ids after the record they stand for.

A rule that restricts each athlete to the people allowed to see that athlete
makes one key per record, and the key's value is the record id. Nobody names
those keys, so without this every screen would show a raw id. A key is named
from its record's current name and kind, such as "Marisela Durevinius
(athlete)". An archived record's key says so, and a merged record's key names
the record it was merged into when the reader can open that record. A key
whose record the reader cannot open shows a short reference, never the name.
A key someone renamed keeps their name.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.permissions.data_access.dimension_names import key_in_project

RecordState = Literal["current", "archived", "merged", "unavailable"]


@dataclass(frozen=True)
class RecordKey:
    record_id: uuid.UUID
    label: str
    state: RecordState
    merged_into: uuid.UUID | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "record_id": str(self.record_id),
            "label": self.label,
            "state": self.state,
            "merged_into": str(self.merged_into) if self.merged_into else None,
        }


def _record_id(value: str, name: str) -> uuid.UUID | None:
    """The record a key stands for, when its value is an id nobody renamed."""
    if name.strip().casefold() != value.strip().casefold():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        return None


def record_keys(
    session: Session, project_id: uuid.UUID, keys: Iterable[tuple[uuid.UUID, str, str]]
) -> dict[uuid.UUID, RecordKey]:
    """Each record key among ``keys`` (id, value, name), named after its record.

    The names come from what this session can read. A record the reader may
    not open is described without its name, never by its id.
    """
    wanted: dict[uuid.UUID, uuid.UUID] = {}
    for key_id, value, name in keys:
        record = _record_id(value, name)
        if record is not None:
            wanted[key_id] = record
    if not wanted:
        return {}
    records = _entities(session, project_id, set(wanted.values()))
    missing = set(wanted.values()) - set(records)
    merges = _merges(session, project_id, missing) if missing else {}
    keepers = _entities(
        session, project_id, {keeper for keeper, _ in merges.values() if keeper} - set(records)
    )
    labelled: dict[uuid.UUID, RecordKey] = {}
    for key_id, record in wanted.items():
        keeper, retired = merges.get(record, (None, ""))
        if record in records:
            name, kind, archived = records[record]
            label = f"{name} ({kind})"
            labelled[key_id] = (
                RecordKey(record, f"{label}, archived", "archived")
                if archived
                else RecordKey(record, label, "current")
            )
        elif keeper is not None and (keeper in records or keeper in keepers):
            # The retired record's old name is shown only beside a keeper the
            # reader can open, so a hidden record's name never leaks through
            # its merge history.
            name, kind, _ = records.get(keeper) or keepers[keeper]
            labelled[key_id] = RecordKey(
                record, f"{retired}, merged into {name} ({kind})", "merged", keeper
            )
        else:
            # A short reference tells hidden keys apart without naming the record.
            labelled[key_id] = RecordKey(
                record, f"Hidden or deleted record {record.hex[:8]}", "unavailable"
            )
    return labelled


def key_names(session: Session, project_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Every key's display name in the project, with record keys named after records."""
    rows = session.execute(
        text(f"SELECT id, value, name FROM access_keys WHERE {key_in_project('id', ':project')}"),
        {"project": project_id},
    ).all()
    labels = record_keys(session, project_id, ((row[0], row[1], row[2]) for row in rows))
    return {row[0]: labels[row[0]].label if row[0] in labels else row[2] for row in rows}


def _entities(
    session: Session, project_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str, bool]]:
    if not ids:
        return {}
    rows = session.execute(
        text(
            "SELECT e.id, e.canonical_name, coalesce(lower(d.display_name), "
            "replace(e.entity_type, '_', ' ')), e.archived_at IS NOT NULL "
            "FROM entities e LEFT JOIN entity_type_definitions d ON d.project_id = e.project_id "
            "AND d.name = e.entity_type AND "
            f"{main_owned_sql('d', table='entity_type_definitions')} "
            "WHERE e.project_id = :project AND e.id = ANY(:ids) AND "
            f"{main_owned_sql('e', table='entities')}"
        ),
        {"project": project_id, "ids": list(ids)},
    ).all()
    return {row[0]: (row[1], row[2], row[3]) for row in rows}


def _merges(
    session: Session, project_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID | None, str]]:
    """Retired record -> (the record it was merged into, how it was named then)."""
    rows = session.execute(
        text(
            "SELECT DISTINCT ON (h.retired_entity_id) h.retired_entity_id, h.keeper_entity_id, "
            "coalesce(h.retired_entity_snapshot_before->>'canonical_name', 'A merged record'), "
            "replace(h.entity_type_name, '_', ' ') FROM entity_merge_history h "
            "WHERE h.project_id = :project AND "
            f"{main_owned_sql('h', table='entity_merge_history')} "
            "AND h.retired_entity_id = ANY(:ids) "
            "ORDER BY h.retired_entity_id, h.merged_at DESC"
        ),
        {"project": project_id, "ids": list(ids)},
    ).all()
    return {row[0]: (row[1], f"{row[2]} ({row[3]})") for row in rows}
