"""Lifecycle operations for entity profile rows."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlmodel import Session

from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles.shared import PROFILE_STALE


def mark_entity_profile_stale(
    session: Session,
    entity_id: uuid.UUID,
    *,
    get_profile: Callable[[Session, uuid.UUID], EntityProfile | None],
) -> None:
    """Mark an existing profile for regeneration after source changes."""

    profile = get_profile(session, entity_id)
    if profile is None:
        return
    profile.freshness_status = PROFILE_STALE
    session.add(profile)
