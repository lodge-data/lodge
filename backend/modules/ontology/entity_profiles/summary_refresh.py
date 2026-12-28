"""Write a record's model summary after the fact, off the request path.

Reads and edits build profiles with the plain summary, so nobody waits for a
model. This is the one place that asks for the better one. It writes the
summary only, and only when the record still reads as it did when the model
was asked: an edit made meanwhile keeps everything it wrote, and the next read
of the record asks again.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_profiles import summary as summaries
from backend.modules.ontology.entity_profiles.claims import profile_properties
from backend.modules.ontology.entity_profiles.fingerprint import (
    entity_profile_source_fingerprint_from_sources,
)
from backend.modules.ontology.entity_profiles.materialization_inputs import (
    materialization_entity,
)
from backend.modules.ontology.entity_profiles.service import get_entity_profile
from backend.modules.ontology.entity_profiles.sources import (
    ProfileSources,
    combined_profile_sources,
)
from backend.modules.ontology.read_model_components import active_component_entity_ids


def refresh_profile_summary(session: Session, entity_id: uuid.UUID) -> bool:
    """Write the model's summary for one record; whether anything was written.

    A model that is off, refused or failing leaves the plain summary in place
    and still marks the profile as answered, so a record is asked about once
    per change and not once per read.
    """

    if not summaries.profile_summary_llm_enabled() or not _claim(session, entity_id):
        return False
    entity = session.get(Entity, entity_id)
    profile = get_entity_profile(session, entity_id)
    if entity is None or profile is None:
        return False
    rendered, sources, plain, wanted = _inputs(session, entity)
    if profile.source_fingerprint != plain:
        return False
    summary = summaries.llm_generated_summary(
        session, entity, profile_properties(rendered), sources
    )
    # The model took seconds. Read everything again, holding the profile's row.
    session.expire_all()
    profile = get_entity_profile(session, entity_id, for_update=True)
    entity = session.get(Entity, entity_id)
    if entity is None or profile is None or profile.source_fingerprint != plain:
        return False
    _, _, still_plain, _ = _inputs(session, entity)
    if still_plain != plain:
        return False
    if summary:
        profile.generated_fields = {**(profile.generated_fields or {}), "summary": summary}
        if "summary" not in (profile.user_override_fields or []):
            profile.summary = summary
    profile.source_fingerprint = wanted
    session.add(profile)
    session.flush()
    return True


def _claim(session: Session, entity_id: uuid.UUID) -> bool:
    """Whether this transaction is the only one asking about the record."""

    return bool(
        session.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"entity_profile_summary:{entity_id}"},
        )
    )


def _inputs(session: Session, entity: Entity) -> tuple[Entity, ProfileSources, str, str]:
    """The record and its evidence as its detail read gathers them, and both fingerprints."""

    sources = combined_profile_sources(
        session,
        active_component_entity_ids(
            session,
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            project_branch_id=entity.project_branch_id,
            entity_id=entity.id,
        ),
    )
    rendered = materialization_entity(session, entity)
    plain, wanted = (
        entity_profile_source_fingerprint_from_sources(rendered, sources, generate_llm_summary=llm)
        for llm in (False, True)
    )
    return rendered, sources, plain, wanted


__all__ = ["refresh_profile_summary"]
