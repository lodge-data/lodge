"""Project-scoped references from video markers to ontology records."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.database_principal import database_principal
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import principal_scope
from backend.models.knowledge.entities import Entity
from backend.models.video import VideoAnnotation
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind


def denied_annotation_entity_ids(
    session: Session,
    project_id: uuid.UUID,
    entity_ids: set[uuid.UUID],
    user: AuthUser | None,
) -> set[uuid.UUID]:
    """The requested ids ``user`` may not link to, from one bulk pass.

    An id is denied when it names no live record in this project and branch,
    or when ``user`` may not read the record. Visibility is decided as
    ``user`` on the caller's governed session; an ungoverned session raises
    ``UngovernedSession`` rather than admitting every record.
    """
    if not entity_ids:
        return set()
    if user is None:
        return set(entity_ids)
    authz = resolve_project_authz(session, project_id, user)
    if authz is None or "ontology.data.read" not in authz.capabilities:
        return set(entity_ids)
    with principal_scope(database_principal(user)):
        rows = visible_rows_for_kind(session, Entity, list(entity_ids), resource_kind="entity")
        live = {
            requested_id: row.id
            for requested_id, row in rows.items()
            if row.project_id == project_id and row.archived_at is None
        }
        hidden = hidden_ids(session, project_id, AssetKind.ENTITY, set(live.values()))
    return {
        requested_id
        for requested_id in entity_ids
        if requested_id not in live or live[requested_id] in hidden
    }


def validate_annotation_entity_links(
    session: Session,
    project_id: uuid.UUID,
    annotations: Sequence[VideoAnnotation],
    user: AuthUser | None,
) -> None:
    """Resolve references in bulk; opening a record still requires its own read policy."""
    entity_ids = {item.entity_id for item in annotations if item.entity_id is not None}
    if denied_annotation_entity_ids(session, project_id, entity_ids, user):
        raise ValueError("Linked record not found in this project and branch")


def annotation_exceeds_duration(
    start_seconds: float, end_seconds: float | None, duration_seconds: float | None
) -> bool:
    """True when a marker reaches past the end of a video of known length."""
    if duration_seconds is None:
        return False
    return start_seconds > duration_seconds or (
        end_seconds is not None and end_seconds > duration_seconds
    )


def owned_marker_sources(
    stored: Sequence[dict], incoming: Sequence[VideoAnnotation]
) -> list[VideoAnnotation]:
    """``incoming`` with ``source`` kept only on markers left exactly as stored.

    ``source`` names the pipeline step that owns a marker and replaces it on
    its next run. Only that step writes it: a client cannot claim a marker for
    a step, and a marker a person changed becomes theirs, so the step leaves
    it alone from then on. ``placed_by`` is copied from the stored marker
    whatever the client sent, so it always names the step that placed it.
    """
    stored_by_id = {
        str(previous.id): previous
        for previous in (VideoAnnotation.model_validate(item) for item in stored)
    }
    result: list[VideoAnnotation] = []
    for marker in incoming:
        previous = stored_by_id.get(str(marker.id))
        unchanged = previous is not None and previous.model_dump(
            exclude={"placed_by"}
        ) == marker.model_dump(exclude={"placed_by"})
        update = {"placed_by": placed_by(previous) if previous is not None else None}
        if marker.source is not None and not unchanged:
            update["source"] = None
        result.append(marker.model_copy(update=update))
    return result


def placed_by(marker: VideoAnnotation) -> str | None:
    """The pipeline step that placed ``marker``; markers placed before
    ``placed_by`` existed still name it in ``source`` until edited."""
    return marker.placed_by or marker.source
