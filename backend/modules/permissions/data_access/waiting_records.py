"""The records a waiting sheet holds back, named for the person deciding.

"22 social accounts hidden" does not say whether to trust a sheet's latest
changes. The person who may confirm it needs to see which records they are,
when each was added or last changed, and what each is linked to (whose
account it is). Held records read as "not found" to everyone, so
``lodge_access_waiting_records`` names them. They are listed only for a sheet
the person may confirm for every rule holding it: they could release those
records anyway. A link to a held record is hidden with it, so the function
also returns what each is linked to. Only linked records row-level security
lets the person read are named.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import visible_ids
from backend.modules.permissions.data_access.waiting_sheets import Sheet

#: Held records named per sheet; the rest are counted.
MAX_NAMED_PER_SHEET = 50
#: Linked records named per held record; the rest are counted.
_MAX_LINKED_NAMES = 3


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _readable_names(session: Session, project_id: uuid.UUID, ids: set[uuid.UUID]) -> dict:
    """The names of the given records the person may read; the rest are left out."""
    readable = visible_ids(session, project_id, AssetKind.ENTITY, ids)
    if not readable:
        return {}
    rows = session.execute(
        text("SELECT id, canonical_name FROM entities WHERE id = ANY(:ids)"),
        {"ids": list(readable)},
    ).all()
    return {entity_id: name for entity_id, name in rows if name}


def named_held_records(
    session: Session, project_id: uuid.UUID, sheets: list[Sheet]
) -> dict[str, list[dict[str, Any]]]:
    """For each given sheet key, its held records, most recently changed first.

    Each record is listed once per sheet even when several rules hold it.
    """
    if not sheets:
        return {}
    owner: dict[tuple[uuid.UUID, uuid.UUID], str] = {}
    for sheet in sheets:
        for source in sheet.sources:
            owner[source] = sheet.key
    rows = session.execute(
        text(
            "SELECT rule_id,mapping_id,target_kind,target_id,record_type,name,"
            "created_at,updated_at,linked FROM public.lodge_access_waiting_records(:p,:per_source)"
        ),
        {"p": project_id, "per_source": MAX_NAMED_PER_SHEET},
    ).all()
    listed: dict[str, dict[tuple[str, uuid.UUID], dict[str, Any]]] = {}
    for row in rows:
        key = owner.get((row.rule_id, row.mapping_id))
        if key is None:
            continue
        records = listed.setdefault(key, {})
        ident = (row.target_kind, row.target_id)
        if ident in records or len(records) >= MAX_NAMED_PER_SHEET:
            continue
        records[ident] = {
            "id": str(row.target_id),
            "kind": row.target_kind,
            "type": row.record_type,
            "name": row.name,
            "added_at": _iso(row.created_at),
            "changed_at": _iso(row.updated_at),
            "linked": list(row.linked or []),
        }
    names = _readable_names(
        session,
        project_id,
        {other for records in listed.values() for r in records.values() for other in r["linked"]},
    )
    named: dict[str, list[dict[str, Any]]] = {}
    for key, records in listed.items():
        for record in records.values():
            found = sorted(
                {names[other] for other in record["linked"] if other in names}, key=str.casefold
            )
            record["linked"] = found[:_MAX_LINKED_NAMES]
            record["linked_total"] = len(found)
        # Rows come most recently changed first, so insertion order is kept.
        named[key] = list(records.values())
    return named


__all__ = ["MAX_NAMED_PER_SHEET", "named_held_records"]
