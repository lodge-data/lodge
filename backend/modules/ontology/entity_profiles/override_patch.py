"""Normalize a selected current edit independently of the full profile cache."""

from collections.abc import Iterable, Mapping
from typing import Any
from uuid import UUID

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_profiles.shared import (
    MAX_PROFILE_PROPERTIES,
    MAX_SUMMARY_LENGTH,
    bounded_property_name,
    bounded_text,
    json_safe,
)
from backend.modules.ontology.timeseries.native_shadow import shadowed_names

#: The parts of ``EntityProfile.user_overrides`` a person edits. The rest of an
#: override (``updated_by``, ``updated_at``) records who edited it and when.
PROFILE_EDIT_FIELDS = ("display_name", "summary", "aliases", "properties")


def profile_override_patch(
    entity: Entity,
    *,
    actor_id: UUID | None,
    display_name: str | None,
    summary: str | None,
    aliases: Iterable[str] | None,
    properties: Mapping[str, Any] | None,
) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if display_name is not None:
        name = bounded_text(display_name, max_length=512).strip()
        if not name:
            raise ValueError("display_name must not be empty")
        patch["display_name"] = name
    if summary is not None:
        patch["summary"] = bounded_text(summary, max_length=MAX_SUMMARY_LENGTH)
    if aliases is not None:
        requested = list(aliases)
        if len(requested) > 100:
            raise ValueError("aliases must include at most 100 values")
        cleaned: list[str] = []
        seen: set[str] = set()
        for value in requested:
            alias = bounded_text(value, max_length=512).strip()
            if not alias:
                raise ValueError("aliases must not include empty values")
            if alias.casefold() not in seen:
                seen.add(alias.casefold())
                cleaned.append(alias)
        patch["aliases"] = cleaned
    if properties is not None:
        if len(properties) > MAX_PROFILE_PROPERTIES:
            raise ValueError(
                f"profile properties must include at most {MAX_PROFILE_PROPERTIES} keys"
            )
        safe: dict[str, Any] = {}
        shadowed = shadowed_names(entity)
        for key, value in properties.items():
            name = bounded_property_name(key)
            if value is None and name in shadowed:
                continue
            if name in safe:
                raise ValueError(f"duplicate profile property name after normalization: {name}")
            safe[name] = json_safe(value)
        if safe:
            patch["properties"] = safe
    if patch:
        patch.update(
            updated_by=str(actor_id) if actor_id else None, updated_at=utcnow().isoformat()
        )
    return patch


def apply_entity_patch(entity: Entity, patch: Mapping[str, Any]) -> None:
    if "display_name" in patch:
        name = patch["display_name"]
        entity.canonical_name = name
        if name not in (entity.aliases or []):
            entity.aliases = [*(entity.aliases or []), name]
    if "summary" in patch:
        entity.context_summary = patch["summary"]
    if "aliases" in patch:
        entity.aliases = patch["aliases"]
    if "properties" in patch:
        entity.properties = {**(entity.properties or {}), **patch["properties"]}
