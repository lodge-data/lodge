"""Numeric effects read complete protected inputs before calculating deltas."""

from __future__ import annotations

import math
from typing import Any, TypeGuard

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.authority import run_write_authority
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_refs import _render_property_map
from backend.modules.ontology.operations.effects_writes import write_effect_properties
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.person_decision import person_decisions
from backend.modules.ontology.operations.protected_values import effect_properties
from backend.modules.ontology.projection.contract import ProjectionEnvelope


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def execute_numeric_adjustment(
    session: Session,
    *,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    kind = "adjust_target_numeric_properties"
    target_entity = context.target
    adjustments = _render_property_map(effect.get("adjustments"), run, context)
    properties = effect_properties(session, target_entity, list(adjustments))
    updated: dict[str, int | float] = {}
    for property_name, delta in adjustments.items():
        current = properties.get(property_name, 0)
        if not _is_finite_number(current):
            raise OperationValidationError(
                f"target property {property_name!r} must be numeric before adjustment"
            )
        if not _is_finite_number(delta):
            raise OperationValidationError(
                f"adjustment for {property_name!r} must resolve to a finite number"
            )
        next_value = current + delta
        properties[property_name] = next_value
        updated[property_name] = next_value
    # Computed from the effective value, then recorded as action-owned.
    # Writing ``properties`` straight back left the result in storage
    # materialization purges, so a running total silently reset to the
    # source value on the next rebuild.
    written = write_effect_properties(
        session,
        run=run,
        entity=target_entity,
        properties=updated,
        decisions=person_decisions(run, effect.get("adjustments") or {}),
        authority=run_write_authority(session, run),
        envelope=envelope,
        effect_index=effect_index,
    )
    return {
        "kind": kind,
        "entity_id": str(target_entity.id),
        "adjustments": adjustments,
        **written,
    }
