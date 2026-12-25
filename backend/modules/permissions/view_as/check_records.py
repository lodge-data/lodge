"""What each record a persona check lists actually is, for the person reading it.

A check stores one name per record (``checks._names``). Many records are named
after their type ("Touchpoint summary"), or have no name, so the name alone
does not tell one record from another. This module reads, for the viewer and
at read time, what tells them apart: its name, the title and fields its
type's summary card chose, its short property values, and the records it is
linked to. Which of those read as the record's title and facts is the
record card's rule (``checkRecord.ts`` reuses ``entityDetailFacts.ts``), so a
check row and a record card never disagree about a record.

Row-level security decides everything here. The session must be the viewer's
governed request session: a record the viewer cannot read gets no detail,
only ``readable: false``, and a linked record or relationship the viewer
cannot read is never named.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import readable_values
from backend.modules.permissions.data_access.record_admission import visible_ids

# A check reads Main, so each type's card is Main's.
_MAIN_TYPES = main_owned_sql(None, table="entity_type_definitions")

#: Linked records named per record; the rest are counted.
_MAX_LINKED_NAMES = 3
#: Property values sent per record. Only short scalar values tell records apart.
_MAX_PROPERTIES = 40
_MAX_VALUE_CHARS = 300


def _record_kinds(result: dict[str, Any]) -> dict[str, str]:
    """The asset kind of each record the result lists, from the group it is listed under."""
    kind_of_group = {group["key"]: group["asset_kind"] for group in result.get("groups", [])}
    kinds: dict[str, str] = {}
    confirming = result.get("confirming") or {}
    for items in (
        result.get("violations", []),
        result.get("drift", []),
        confirming.get("violations", []),
        confirming.get("drift", []),
    ):
        for item in items:
            kind = kind_of_group.get(item.get("group", ""))
            if kind is None:
                continue
            for key in ("records", "gained", "lost"):
                for rid in item.get(key) or []:
                    kinds[rid] = kind
    return kinds


def _uuids(values: Iterable[str]) -> list[uuid.UUID]:
    found = []
    for value in values:
        try:
            found.append(uuid.UUID(value))
        except ValueError:
            continue
    return found


def _readable(session: Session, project_id: uuid.UUID, kinds: dict[str, str]) -> set[str]:
    """The listed records the viewer can read, decided by row-level security."""
    by_kind: dict[str, list[str]] = defaultdict(list)
    for rid, kind in kinds.items():
        by_kind[kind].append(rid)
    readable: set[str] = set()
    for kind, rids in by_kind.items():
        try:
            asset_kind = AssetKind(kind)
            found = visible_ids(session, project_id, asset_kind, _uuids(rids))
        except ValueError:
            # A kind with no project column cannot be admitted per project, so
            # nothing of it is shown as readable here.
            continue
        readable.update(str(rid) for rid in found)
    return readable


def _short_scalars(properties: dict[str, Any], first: list[str]) -> dict[str, Any]:
    """The record's short scalar property values, the only kind that tells records apart.

    Keys in ``first`` (the card's chosen fields) are taken before the rest, so
    the cap never drops a field the type's author picked.
    """
    kept: dict[str, Any] = {}
    chosen = list(dict.fromkeys(key for key in first if key in properties))
    order = chosen + [key for key in properties if key not in chosen]
    for key in order:
        value = properties[key]
        if isinstance(value, str) and len(value) > _MAX_VALUE_CHARS:
            continue
        if isinstance(value, (str, int, float, bool)):
            kept[key] = value
            if len(kept) == _MAX_PROPERTIES:
                break
    return kept


def _cards(session: Session, project_id: uuid.UUID, types: set[str]) -> dict[str, dict[str, Any]]:
    """Each entity type's summary card: the title property and fields its author chose."""
    if not types:
        return {}
    rows = session.execute(
        text(
            "SELECT name, summary_card FROM entity_type_definitions "
            f"WHERE project_id = :p AND {_MAIN_TYPES} AND name = ANY(:names)"
        ),
        {"p": project_id, "names": sorted(types)},
    ).all()
    return {name: card or {} for name, card in rows}


def _linked(
    session: Session, project_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> dict[str, tuple[list[str], int]]:
    """The names of the records each entity is linked to, and how many there are.

    Both the relationship and the record at its other end must be readable by
    the viewer; anything else is neither named nor counted.
    """
    if not entity_ids:
        return {}
    rows = session.execute(
        text(
            "SELECT id, from_entity_id, to_entity_id FROM entity_relationships "
            "WHERE project_id = :p AND (from_entity_id = ANY(:ids) OR to_entity_id = ANY(:ids))"
        ),
        {"p": project_id, "ids": entity_ids},
    ).all()
    if not rows:
        return {}
    links = visible_ids(session, project_id, AssetKind.RELATIONSHIP, [row[0] for row in rows])
    wanted = set(entity_ids)
    pairs: list[tuple[uuid.UUID, uuid.UUID]] = []
    for rel_id, source, target in rows:
        if rel_id not in links:
            continue
        if source in wanted and target != source:
            pairs.append((source, target))
        if target in wanted and target != source:
            pairs.append((target, source))
    others = visible_ids(session, project_id, AssetKind.ENTITY, [other for _, other in pairs])
    names: dict[uuid.UUID, str] = {}
    if others:
        named = session.execute(
            text("SELECT id, canonical_name FROM entities WHERE id = ANY(:ids)"),
            {"ids": list(others)},
        ).all()
        names = {entity_id: name for entity_id, name in named}
    # dict keys keep first-seen order and dedupe names in one pass.
    linked: dict[str, dict[str, None]] = defaultdict(dict)
    for entity_id, other in pairs:
        name = names.get(other)
        if name:
            linked[str(entity_id)][name] = None
    return {
        rid: (sorted(found, key=str.casefold)[:_MAX_LINKED_NAMES], len(found))
        for rid, found in linked.items()
    }


def _entities(
    session: Session, project_id: uuid.UUID, ids: list[uuid.UUID]
) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = session.execute(
        text(
            "SELECT id, entity_type, canonical_name, properties FROM entities "
            "WHERE project_id = :p AND id = ANY(:ids)"
        ),
        {"p": project_id, "ids": ids},
    ).all()
    cards = _cards(session, project_id, {row[1] for row in rows})
    linked = _linked(session, project_id, [row[0] for row in rows])
    # Protected values live apart from the row; only those the viewer may read come back.
    protected = readable_values(session, AssetKind.ENTITY, [row[0] for row in rows])
    described: dict[str, dict[str, Any]] = {}
    for entity_id, entity_type, name, public in rows:
        properties = {**(public or {}), **protected.get(entity_id, {})}
        card = cards.get(entity_type, {})
        title_key = card.get("title_property")
        card_title = properties.get(title_key) if isinstance(title_key, str) else None
        fields = card.get("fields")
        card_fields = (
            [f for f in fields if isinstance(f, str)] if isinstance(fields, list) else None
        )
        names, total = linked.get(str(entity_id), ([], 0))
        described[str(entity_id)] = {
            "name": name,
            "card_title": card_title if isinstance(card_title, (str, int, float)) else None,
            "card_fields": card_fields,
            "properties": _short_scalars(properties, card_fields or []),
            "linked": names,
            "linked_total": total,
        }
    return described


def describe_records(
    session: Session, project_id: uuid.UUID, result: dict[str, Any] | None
) -> dict[str, dict[str, Any]]:
    """For every record the check lists: its kind, whether the viewer can read it, and what it is.

    ``name``, ``card_title``, ``card_fields``, ``properties`` and ``linked`` are
    filled only for readable entities, with only the values the viewer may read.
    Other kinds are named by the check's stored name, which is their own name.
    """
    if not result:
        return {}
    kinds = _record_kinds(result)
    readable = _readable(session, project_id, kinds)
    entity_ids = _uuids(
        rid for rid, kind in kinds.items() if kind == AssetKind.ENTITY.value and rid in readable
    )
    entities = _entities(session, project_id, entity_ids)
    return {
        rid: {"kind": kind, "readable": rid in readable, **entities.get(rid, {})}
        for rid, kind in kinds.items()
    }


__all__ = ["describe_records"]
