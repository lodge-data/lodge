"""The marker step a pipeline-placed marker names, and what a person's edit of it corrects.

A step stamps its markers with ``pipeline:<definition id>:<node key>``. The
step's config may name properties of the linked entity that a person's edit
of those markers corrects: ``corrected_start_property`` and
``corrected_end_property`` take a moved marker's times, and
``corrected_times_property`` takes the times of all the entity's markers from
that step, for steps that place several.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.models.pipelines import ManagedPipelineNode, ManagedPipelineNodeType

_PREFIX = "pipeline:"


def marker_source(definition_id: uuid.UUID, node_key: str) -> str:
    """The ``source`` a step stamps on its markers; stable across runs and versions."""
    return f"{_PREFIX}{definition_id}:{node_key}"


def parse_marker_source(source: str) -> tuple[uuid.UUID, str] | None:
    """The definition id and node key ``source`` names, or None for any other text."""
    definition, _, node_key = source.removeprefix(_PREFIX).partition(":")
    if not source.startswith(_PREFIX) or not node_key:
        return None
    try:
        return uuid.UUID(definition), node_key
    except ValueError:
        return None


@dataclass(frozen=True)
class CorrectionProperties:
    start: str | None
    end: str | None
    times: str | None


def correction_properties(config: dict[str, Any]) -> CorrectionProperties | None:
    """The entity properties a marker step's corrections fill, or None."""

    def name(key: str) -> str | None:
        return str(config.get(key) or "").strip() or None

    found = CorrectionProperties(
        start=name("corrected_start_property"),
        end=name("corrected_end_property"),
        times=name("corrected_times_property"),
    )
    return found if (found.start or found.end or found.times) else None


def step_correction_properties(
    session: Session, project_id: uuid.UUID, source: str
) -> CorrectionProperties | None:
    """The correction properties of the step ``source`` names, read from its
    current config; None when the step no longer exists or corrects nothing."""
    parsed = parse_marker_source(source)
    if parsed is None:
        return None
    definition_id, node_key = parsed
    node = session.exec(
        select(ManagedPipelineNode).where(
            col(ManagedPipelineNode.definition_id) == definition_id,
            col(ManagedPipelineNode.project_id) == project_id,
            col(ManagedPipelineNode.node_key) == node_key,
            col(ManagedPipelineNode.node_type) == ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value,
        )
    ).first()
    return correction_properties(node.config or {}) if node is not None else None
