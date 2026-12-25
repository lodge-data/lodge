"""Profile patches for the ontology correction tool: parsing and the property rules.

A profile patch sets one flat value, checked against the entity type exactly as
the other entity write surfaces check theirs: the value is normalized to its
declared type or refused, an undeclared property is refused, a property marked
temporal (or a coordinate of a temporal geo binding) is refused with a message
naming the tool's own ``time_series_observations`` group, which takes the dated
value, and replacing a different value is refused unless the patch says
``correction: true``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.property_writes.schema import write_schemas_by_type
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import (
    WriteContext,
    kept_shadow_clears,
    kept_shadow_message,
    prepare_property_write,
)

OBSERVATION_GROUP = "correct_ontology_records.time_series_observations"
PROFILE_FIELDS = frozenset({"display_name", "summary"})

ProfileSpec = tuple[uuid.UUID, str, Any, str]
ResolvedProfile = tuple[Entity, str, Any, str]


def parse_profile_patches(
    profile_patches: list[Any],
    *,
    parse_uuid: Callable[[Any, str], uuid.UUID],
    parse_evidence: Callable[[dict[str, Any], str], str],
) -> tuple[list[ProfileSpec], set[tuple[uuid.UUID, str]]]:
    """The patches, and the (entity, property) pairs each marks a correction."""

    specs: list[ProfileSpec] = []
    corrections: set[tuple[uuid.UUID, str]] = set()
    for index, item in enumerate(profile_patches):
        if not isinstance(item, dict):
            raise ValueError(f"profile_patches[{index}] must be an object")
        entity_id = parse_uuid(item.get("entity_id"), f"profile_patches[{index}].entity_id")
        property_name = str(item.get("property_name") or "").strip()
        if not property_name:
            raise ValueError(f"profile_patches[{index}].property_name is required")
        if "value" not in item:
            raise ValueError(f"profile_patches[{index}].value is required")
        evidence = parse_evidence(item, f"profile_patches[{index}]")
        correction = item.get("correction", False)
        if not isinstance(correction, bool):
            raise ValueError(f"profile_patches[{index}].correction must be true or false")
        if correction:
            corrections.add((entity_id, property_name))
        specs.append((entity_id, property_name, item["value"], evidence))
    return specs, corrections


def check_profile_patches(
    session: Session,
    resolved: list[ResolvedProfile],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    corrections: set[tuple[uuid.UUID, str]],
) -> list[ResolvedProfile]:
    """The patches with their values normalized; ``ValueError`` on a refusal.

    ``display_name`` and ``summary`` are profile fields, not properties, and
    pass through unchecked.
    """

    if not resolved:
        return resolved
    schemas = write_schemas_by_type(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_types={entity.entity_type for entity, _, _, _ in resolved},
        property_names={name for _, name, _, _ in resolved if name not in PROFILE_FIELDS},
    )
    checked: list[ResolvedProfile] = []
    for entity, property_name, value, evidence in resolved:
        if property_name in PROFILE_FIELDS:
            checked.append((entity, property_name, value, evidence))
            continue
        plan = prepare_property_write(
            {property_name: value},
            schemas.get(entity.entity_type),
            context=WriteContext(
                entity_type=entity.entity_type,
                project_id=project_id,
                entity_id=entity.id,
                agent_observation_tool=OBSERVATION_GROUP,
                allow_dated=False,
                current=entity.properties or {},
                corrects=(
                    frozenset({property_name})
                    if (entity.id, property_name) in corrections
                    else frozenset()
                ),
            ),
        )
        if kept_shadow_clears({property_name: value}, entity):
            raise PropertyWriteError(kept_shadow_message(property_name))
        checked.append((entity, property_name, plan.flat[property_name], evidence))
    return checked


__all__ = ["OBSERVATION_GROUP", "check_profile_patches", "parse_profile_patches"]
