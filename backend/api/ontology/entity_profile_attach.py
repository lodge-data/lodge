"""Profile attachment helpers for entity read endpoints."""

from __future__ import annotations

import uuid
from datetime import timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles.service import (
    ensure_profile_and_summary_state,
    entity_profile_to_public_dict,
)
from backend.modules.ontology.entity_profiles.sources import ProfileSources
from backend.modules.ontology.entity_profiles.visibility import visible_profile_properties
from backend.modules.permissions.data_access.operation_gate import OperationRefused
from backend.modules.permissions.data_access.rules import AccessOperation


def _attach_profile(
    session: Session,
    *,
    entity: Entity,
    rendered: dict[str, Any],
    actor_id: uuid.UUID | None,
    sources: ProfileSources | None = None,
    operation: AccessOperation = "read",
) -> tuple[dict[str, Any], bool]:
    """Attach the consolidated profile, filtered for ``operation``.

    Also says whether the record still waits for its model summary, which the
    caller queues once its own transaction is over.
    """

    try:
        profile, summary_pending = ensure_profile_and_summary_state(
            session,
            entity,
            actor_id=actor_id,
            sources=sources,
        )
    except OperationRefused:
        rendered["profile"] = None
        return rendered, False
    attached = _apply_profile_to_rendered(
        session,
        entity=entity,
        rendered=rendered,
        profile=profile,
        operation=operation,
    )
    return attached, summary_pending


def _attach_existing_profile(
    session: Session,
    *,
    entity: Entity,
    rendered: dict[str, Any],
    profile: EntityProfile | None,
    operation: AccessOperation = "read",
    refused: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Attach an already-materialized profile without any database writes.

    List surfaces serve whatever profile row exists, stale included, and fall
    back to the raw rendered entity when none was materialized yet. The detail
    endpoint remains the path that (re)materializes profiles.

    The property VALUES are the one part of a stale profile a list must not
    serve: an entity a materialization has written since the profile was
    snapshotted (hourly readings, daily bars) would otherwise read as its
    values on the day someone edited its name, and nothing on the list path
    ever refreshes that. When the entity row is newer than the snapshot the
    row's own properties are overlaid instead, and the payload says the
    profile is stale so the summary and claims are read as dated.

    ``refused`` is the record's batched ``operation_denials`` entry for
    ``operation`` (see ``visible_profile_properties``).
    """

    if profile is None:
        rendered["profile"] = None
        return rendered
    snapshot_is_behind = _entity_written_after(entity, profile)
    return _apply_profile_to_rendered(
        session,
        entity=entity,
        rendered=rendered,
        profile=profile,
        operation=operation,
        profile_properties=entity.properties if snapshot_is_behind else None,
        report_stale=snapshot_is_behind,
        refused=refused,
    )


def _entity_written_after(entity: Entity, profile: EntityProfile) -> bool:
    """True when the entity row changed after the profile snapshot was taken."""

    written = entity.updated_at
    snapshotted = profile.materialized_at
    if written is None or snapshotted is None:
        return False
    if written.tzinfo is None:
        written = written.replace(tzinfo=timezone.utc)
    if snapshotted.tzinfo is None:
        snapshotted = snapshotted.replace(tzinfo=timezone.utc)
    return written > snapshotted


def _apply_profile_to_rendered(
    session: Session,
    *,
    entity: Entity,
    rendered: dict[str, Any],
    profile: EntityProfile,
    operation: AccessOperation,
    profile_properties: dict[str, Any] | None = None,
    report_stale: bool = False,
    refused: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Overlay the profile onto the rendered entity, redacting before serializing.

    ``profile_properties`` replaces the snapshot's values (the entity's own, when
    the row is newer than the snapshot); ``report_stale`` marks the payload's
    freshness so a reader knows the summary and claims predate those values.

    The operation filter runs BEFORE ``entity_profile_to_public_dict`` on purpose.
    A profile is not just a copy of the property values: it carries a GENERATED
    SUMMARY that quotes them and CLAIM GROUPS that each carry their property's
    current value. Filtering the properties dict after serialization would
    withhold the field while the summary still recited it.

    Row-level security withholds the whole profile row of a record whose
    protected value the caller is not cleared for, so a profile that reaches
    here never quotes one. Protected values the caller may read are not in the
    profile snapshot; the rendered entity already rejoined them, so they are kept.
    """
    candidate = dict(
        profile_properties if profile_properties is not None else profile.profile_properties or {}
    )
    visible_properties = visible_profile_properties(
        session,
        entity=entity,
        profile_properties=candidate,
        operation=operation,
        refused=refused,
    )
    public_names = set(entity.properties or {})
    protected = {
        name: value
        for name, value in (rendered.get("properties") or {}).items()
        if name not in public_names and name not in visible_properties
    }
    profile_payload = entity_profile_to_public_dict(
        profile,
        properties=visible_properties,
        withheld=frozenset(candidate) - frozenset(visible_properties),
    )
    if report_stale:
        profile_payload["freshness"] = {**profile_payload.get("freshness", {}), "status": "stale"}
    rendered["canonical_name"] = profile.display_name
    rendered["context_summary"] = profile_payload["summary"]
    rendered["properties"] = {**protected, **visible_properties}
    rendered["profile"] = profile_payload
    return rendered


def _overridden_display_names(
    session: Session, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The names people set, for rows that carry no profile.

    A materialization rewrites ``entities.canonical_name`` from its source
    column on every run, and the profile's display-name override is applied
    on the read paths that attach a profile. The summary and projected views
    skip profiles for weight, and so showed the raw column: an instrument a
    person had named read as its ticker again an hour after the rename. This
    is the one profile column those views do need, loaded once per page.
    """

    if not entity_ids:
        return {}
    stmt = select(EntityProfile.entity_id, EntityProfile.display_name).where(
        col(EntityProfile.entity_id).in_(entity_ids),
        col(EntityProfile.user_override_fields).contains(["display_name"]),
    )
    return {
        entity_id: display_name
        for entity_id, display_name in session.execute(stmt).all()
        if display_name
    }


def _existing_profiles_by_entity_id(
    session: Session,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, EntityProfile]:
    if not entity_ids:
        return {}
    rows = session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id).in_(entity_ids))
    ).all()
    return {row.entity_id: row for row in rows}


__all__ = [
    "_attach_existing_profile",
    "_attach_profile",
    "_existing_profiles_by_entity_id",
    "_overridden_display_names",
]
