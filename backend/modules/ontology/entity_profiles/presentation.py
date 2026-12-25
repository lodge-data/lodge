"""Profile presentation helpers kept separate from persistence orchestration."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles import claims, serialization
from backend.modules.ontology.entity_profiles.sources import ProfileSources


def generated_summary(
    entity: Entity,
    properties: Mapping[str, Any],
    sources: ProfileSources,
    session: Session | None,
    *,
    generate_llm_summary: bool,
    llm_generator: Callable[[Session, Entity, Mapping[str, Any], ProfileSources], str | None],
    deterministic_generator: Callable[[Entity, Mapping[str, Any], ProfileSources], str],
) -> str:
    if generate_llm_summary and session is not None:
        generated = llm_generator(session, entity, properties, sources)
        if generated:
            return generated
    return deterministic_generator(entity, properties, sources)


def entity_profile_to_public_dict(
    profile: EntityProfile,
    *,
    properties: Mapping[str, Any] | None,
    withheld: Collection[str] = (),
) -> dict[str, Any]:
    """Serialize a profile without defaulting the caller's filtered properties."""

    return serialization.entity_profile_to_public_dict(
        profile,
        properties=properties,
        withheld=withheld,
        claim_group_filter=claims.visible_claim_groups,
    )


__all__ = ["entity_profile_to_public_dict", "generated_summary"]
