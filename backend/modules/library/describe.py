"""Plain-language descriptions of how a change alters who can see items."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.modules.library.authorization import authorize_call
from backend.modules.library.operations import AccessTransition


def _names(
    session: Session,
    project_id: uuid.UUID,
    key_ids: Iterable[uuid.UUID],
    dimension_ids: Iterable[uuid.UUID],
    actor: AuthUser | None,
):
    ids = list(dict.fromkeys([*key_ids, *dimension_ids]))
    key_names: dict[uuid.UUID, str] = {}
    dimension_names: dict[uuid.UUID, str] = {}
    if ids:
        authorize_call(session, actor, "access_names", {"project": project_id, "ids": ids})
        raw = session.execute(
            text("SELECT lodge_library_access_names(:project, CAST(:ids AS uuid[]))"),
            {"project": project_id, "ids": ids},
        ).scalar_one()
        for ident, entry in raw.items():
            if entry["type"] == "key":
                key_names[uuid.UUID(ident)] = entry["name"]
            else:
                dimension_names[uuid.UUID(ident)] = entry["name"]
    return key_names, dimension_names


def _join(values: list[str], conjunction: str = "and") -> str:
    if len(values) <= 1:
        return "".join(values)
    return f"{', '.join(values[:-1])} {conjunction} {values[-1]}"


def _clauses(scopes: list[dict]) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
    return {
        uuid.UUID(clause["dimension_id"]): frozenset(
            uuid.UUID(key) for key in clause["acceptable_keys"]
        )
        for clause in scopes
    }


def describe_transition(
    session: Session,
    project_id: uuid.UUID,
    transition: AccessTransition,
    *,
    actor: AuthUser | None = None,
) -> str:
    """What the change does to one group of items, for example
    "adds the PII marking and limits access to Department: Quality"."""
    before = _clauses(transition.from_scopes)
    after = _clauses(transition.to_scopes)
    key_ids = [key for keys in (*before.values(), *after.values()) for key in keys]
    key_ids += [*transition.from_markings, *transition.to_markings]
    key_names, dimension_names = _names(session, project_id, key_ids, [*before, *after], actor)
    added_markings = [
        key_names.get(m, "a marking")
        for m in transition.to_markings
        if m not in transition.from_markings
    ]
    removed_markings = [
        key_names.get(m, "a marking")
        for m in transition.from_markings
        if m not in transition.to_markings
    ]
    parts: list[str] = []
    if added_markings:
        parts.append(
            f"adds the {_join(added_markings)} marking{'s' if len(added_markings) > 1 else ''}"
        )
    if removed_markings:
        parts.append(
            f"removes the {_join(removed_markings)} marking"
            f"{'s' if len(removed_markings) > 1 else ''}"
        )
    for dimension, keys in after.items():
        if before.get(dimension) == keys:
            continue
        label = dimension_names.get(dimension, "a group")
        names = _join(sorted(key_names.get(k, "a value") for k in keys), "or")
        parts.append(
            f"limits access to {label}: {names}"
            if dimension not in before
            else f"changes the {label} restriction to {names}"
        )
    for dimension in before:
        if dimension not in after:
            parts.append(f"removes the {dimension_names.get(dimension, 'group')} restriction")
    return _join(parts) if parts else "changes who can see them"


def describe_move(
    session: Session,
    project_id: uuid.UUID,
    item_count: int,
    destination: str,
    transitions: list[AccessTransition],
    *,
    actor: AuthUser | None = None,
) -> tuple[int, str | None]:
    """(items whose visibility changes, the confirmation sentence or None)."""
    if not transitions:
        return 0, None
    total = sum(item.count for item in transitions)
    effects = _join(
        [describe_transition(session, project_id, item, actor=actor) for item in transitions]
    )
    noun = "item" if item_count == 1 else "items"
    return total, f"Moving {item_count} {noun} to {destination} {effects}."
