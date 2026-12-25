"""Which of a record's hand edits stand against a new write, and which it replaces.

A person's hand edit outranks an automation: an operation that re-derives a
field must not quietly undo a correction. It does not outrank a later decision
by a person, whichever screen or app that person made it in. A write therefore
says, property by property, which of its values a person decided and when
(``PersonDecision``). A value with no decision is an automation's.

Twin implementation: ``lodge_patch_current_profile`` applies the same rule in
SQL for records whose profile the caller may not read (migration 0970).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Final, Literal

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_ledger.fold import fold_action_writeback, fold_user_overrides
from backend.modules.ontology.entity_ledger.kinds import (
    HUMAN_EDIT,
    PROPERTY_KEY_PREFIX,
    SCOPE_PROFILE,
)
from backend.modules.ontology.entity_ledger.store import load_ledger_rows

#: Why a value a write carried is not the record's value.
HAND_EDIT: Final = "hand_edit"
NOT_CURRENT: Final = "not_current"
NotAppliedReason = Literal["hand_edit", "not_current"]

_MESSAGES: dict[str, str] = {
    HAND_EDIT: (
        "{name!r} was not changed. A person edited it by hand, and only a later decision by a "
        "person replaces a hand edit. Neither Lodge nor the source was changed."
    ),
    NOT_CURRENT: (
        "{name!r} still shows the value that holds now. This one was added to its history with "
        "its own date, and the source was not changed."
    ),
}


@dataclass(frozen=True)
class PersonDecision:
    """The person who decided a value and when."""

    person_id: uuid.UUID
    at: datetime


@dataclass(frozen=True)
class HandEdit:
    """A property's current hand edit: the value, who made it and when."""

    value: Any
    actor_id: str | None
    at: str | None

    def stands_against(self, decision: PersonDecision | None) -> bool:
        if decision is None:
            return True
        return self.at is not None and _utc(datetime.fromisoformat(self.at)) > _utc(decision.at)

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "actor_id": self.actor_id, "at": self.at}


@dataclass(frozen=True)
class ActionWrite:
    """What one action write did: the profile it wrote and the values it did not apply."""

    #: ``None`` when the caller may not read the record's profile.
    profile: EntityProfile | None
    not_applied: Mapping[str, NotAppliedReason] = field(default_factory=dict)

    def applied(self, properties: Mapping[str, Any]) -> dict[str, Any]:
        """``properties`` without the ones that did not become the record's value."""
        return {name: value for name, value in properties.items() if name not in self.not_applied}


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def not_applied_message(name: str, reason: NotAppliedReason) -> str:
    return _MESSAGES[reason].format(name=name)


def not_applied_entries(
    entity: Entity, properties: Mapping[str, Any], reasons: Mapping[str, NotAppliedReason]
) -> list[dict[str, Any]]:
    """What a run's result says about the values of ``properties`` the record did not take."""
    return [
        {
            "entity_id": str(entity.id),
            "property": name,
            "value": properties[name],
            "reason": reason,
            "message": not_applied_message(name, reason),
        }
        for name, reason in reasons.items()
    ]


def hand_edits(
    session: Session, entity: Entity, overrides: Mapping[str, Any], names: Collection[str]
) -> dict[str, HandEdit]:
    """The hand edits ``overrides`` holds for ``names``, each with who made it and when.

    The profile stores one editor and time for the whole layer; the ledger
    keeps them per property.
    """
    held = {
        name: value
        for name, value in dict(overrides.get("properties") or {}).items()
        if name in names
    }
    if not held:
        return {}
    ledger = {
        row.contribution_key: row.payload
        for row in load_ledger_rows(session, [entity])[entity.id]
        if row.source_asset_kind == HUMAN_EDIT and row.write_scope == SCOPE_PROFILE
    }
    layer = {"actor_id": overrides.get("updated_by"), "at": overrides.get("updated_at")}
    edits: dict[str, HandEdit] = {}
    for name, value in held.items():
        made = {**layer, **ledger.get(f"{PROPERTY_KEY_PREFIX}{name}", {})}
        edits[name] = HandEdit(value=value, actor_id=made["actor_id"], at=made["at"])
    return edits


def owned_property_names(
    session: Session, entities: Iterable[Entity]
) -> dict[uuid.UUID, frozenset[str]]:
    """Each record's properties a hand edit or an operation owns.

    Materialization re-applies those layers over ``Entity.properties``, so a
    writer that sets one of these there alone is undone by the next run, after
    its value already reached the source. Such a write goes through
    ``ownership.apply_action_writeback``.
    """
    members = list(entities)
    if not members:
        return {}
    profiles = {
        entity_id: (overrides, writeback)
        for entity_id, overrides, writeback in session.exec(
            select(
                EntityProfile.entity_id,
                EntityProfile.user_overrides,
                EntityProfile.action_writeback,
            ).where(col(EntityProfile.entity_id).in_([entity.id for entity in members]))
        ).all()
    }
    owned: dict[uuid.UUID, frozenset[str]] = {}
    for entity_id, rows in load_ledger_rows(session, members).items():
        layers = [
            fold_user_overrides(rows),
            fold_action_writeback(rows),
            *profiles.get(entity_id, ()),
        ]
        owned[entity_id] = frozenset(
            name for layer in layers for name in ((layer or {}).get("properties") or {})
        )
    return owned


__all__ = [
    "HAND_EDIT",
    "NOT_CURRENT",
    "ActionWrite",
    "HandEdit",
    "NotAppliedReason",
    "PersonDecision",
    "hand_edits",
    "not_applied_entries",
    "not_applied_message",
    "owned_property_names",
]
