"""Write a governed operation's flat values into the profile's layers.

``ownership.apply_action_writeback`` decides what a write is; this module
stores it: the action layer always, and the human layer where a person's
decision replaces an earlier hand edit.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_ledger.store import record_action_write, record_profile_patch
from backend.modules.ontology.entity_profiles.action_changes import (
    USER_LAYER,
    record_action_property_provenance,
    rendered_properties,
    supersede_property_provenance,
)
from backend.modules.ontology.entity_profiles.hand_edits import (
    HandEdit,
    PersonDecision,
    hand_edits,
)
from backend.modules.ontology.entity_profiles.service import (
    PROFILE_STALE,
    ensure_entity_profile,
    get_entity_profile,
    sync_entity_property_values,
)


def _profile_for_writeback(
    session: Session,
    entity: Entity,
    *,
    actor_id: uuid.UUID | None,
) -> EntityProfile:
    """The profile row a write needs: its action writeback and user overrides.

    Writes do not refresh the derived profile. Rematerializing here ran the
    LLM summary inside every operation request (1-4s per click); the write
    marks the profile stale through provenance, and the next read of the
    profile rebuilds it. A missing profile is created without the summary.
    """
    profile = get_entity_profile(session, entity.id)
    if profile is not None:
        return profile
    return ensure_entity_profile(session, entity, actor_id=actor_id, generate_llm_summary=False)


@dataclass(frozen=True)
class WrittenLayer:
    """What writing the flat values did."""

    profile: EntityProfile | None
    #: Values a standing hand edit kept from the record.
    blocked: frozenset[str]
    changed: list[str]


def write_layers(
    session: Session,
    entity: Entity,
    *,
    properties: Mapping[str, Any],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
    projection_envelope: Any | None,
    decisions: Mapping[str, PersonDecision],
) -> WrittenLayer:
    profile = _profile_for_writeback(session, entity, actor_id=actor_id)
    edits = hand_edits(session, entity, profile.user_overrides or {}, properties)
    standing = {name for name, edit in edits.items() if edit.stands_against(decisions.get(name))}
    now = utcnow()
    provenance = {
        name: {
            "operation_run_id": str(operation_run_id) if operation_run_id else None,
            "actor_id": str(actor_id) if actor_id else None,
            "written_at": now.isoformat(),
            # Whether this write is currently visible. Suppression is a fact
            # about the projection, not about the write: the action layer
            # always records the latest governed value, so lifting a human
            # override later reveals *that* value rather than resurrecting an
            # older one.
            "suppressed_by_user_override": name in standing,
        }
        for name in properties
    }
    record_action_write(session, entity, properties=properties, provenance=provenance)
    writeback = dict(profile.action_writeback or {})
    profile.action_writeback = {
        **writeback,
        "properties": {**(writeback.get("properties") or {}), **properties},
        "provenance": {**(writeback.get("provenance") or {}), **provenance},
    }
    session.add(profile)
    _replace_hand_edits(
        session,
        entity,
        profile,
        properties=properties,
        edits={name: edit for name, edit in edits.items() if name not in standing},
        decisions=decisions,
        operation_run_id=operation_run_id,
        now=now,
    )

    # Project in precedence order. The human override wins where it exists.
    prior = rendered_properties(session, entity)
    visible = {name: value for name, value in properties.items() if name not in standing}
    if visible:
        entity.properties = {**dict(entity.properties or {}), **visible}
        session.add(entity)
    session.flush()
    if visible:
        sync_entity_property_values(session, entity)
    if operation_run_id is not None and projection_envelope is not None:
        record_action_property_provenance(
            session,
            entity=entity,
            properties=properties,
            operation_run_id=operation_run_id,
            projection_envelope=projection_envelope,
            actor_id=actor_id,
            suppressed=standing,
        )
    return WrittenLayer(
        profile=profile,
        blocked=frozenset(name for name in standing if edits[name].value != properties[name]),
        # A property "changed" only if the projected value actually moved. A
        # sweep that re-writes the value it already wrote is not a change, and
        # announcing it would wake every property_changed rule on every pass.
        changed=[name for name, value in visible.items() if prior.get(name) != value],
    )


def _replace_hand_edits(
    session: Session,
    entity: Entity,
    profile: EntityProfile,
    *,
    properties: Mapping[str, Any],
    edits: Mapping[str, HandEdit],
    decisions: Mapping[str, PersonDecision],
    operation_run_id: uuid.UUID | None,
    now: datetime,
) -> None:
    """Make each decided value the record's human value, keeping what it replaced."""
    if not edits:
        return
    overrides = dict(profile.user_overrides or {})
    for name, edit in edits.items():
        patch: dict[str, Any] = {
            "properties": {name: properties[name]},
            "updated_by": str(decisions[name].person_id),
            "updated_at": now.isoformat(),
        }
        record_profile_patch(
            session,
            entity,
            patch,
            notes={
                name: {
                    "operation_run_id": str(operation_run_id) if operation_run_id else None,
                    "replaced": edit.as_dict(),
                }
            },
        )
        overrides = {
            **overrides,
            **patch,
            "properties": {**overrides["properties"], **patch["properties"]},
        }
    profile.user_overrides = overrides
    profile.last_user_edit_at = now
    profile.freshness_status = PROFILE_STALE
    session.add(profile)
    _report_replaced(session, entity, edits)


def _report_replaced(session: Session, entity: Entity, edits: Mapping[str, HandEdit]) -> None:
    from backend.modules.ontology.source_writeback.scope import report_replaced_hand_edits

    supersede_property_provenance(session, entity=entity, names=edits, layer=USER_LAYER)
    report_replaced_hand_edits(entity, edits)


def write_hidden_layers(
    session: Session,
    entity: Entity,
    *,
    properties: Mapping[str, Any],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
    projection_envelope: Any | None,
    decisions: Mapping[str, PersonDecision],
) -> WrittenLayer:
    """:func:`write_layers` for a record whose profile this principal may not read.

    The database function applies the same rule and answers with names only.
    """
    from backend.modules.ontology.entity_profiles.current_edit import (
        current_principal_user,
        write_current_profile_patch,
    )

    patch = {
        "properties": dict(properties),
        "updated_by": str(actor_id) if actor_id else None,
        "updated_at": utcnow().isoformat(),
    }
    result = write_current_profile_patch(
        session,
        entity,
        current_principal_user(session),
        patch,
        actor_id=actor_id,
        action=True,
        operation_run_id=operation_run_id,
        person_decisions=decisions,
    )
    sync_entity_property_values(session, entity)
    suppressed = frozenset(result["suppressed"])
    _report_replaced(
        session,
        entity,
        {name: HandEdit(value=None, actor_id=None, at=None) for name in result["replaced"]},
    )
    if operation_run_id is not None and projection_envelope is not None:
        record_action_property_provenance(
            session,
            entity=entity,
            properties=properties,
            operation_run_id=operation_run_id,
            projection_envelope=projection_envelope,
            actor_id=actor_id,
            suppressed=set(suppressed),
        )
    return WrittenLayer(profile=None, blocked=suppressed, changed=list(result["changed"]))


__all__ = ["WrittenLayer", "write_hidden_layers", "write_layers"]
