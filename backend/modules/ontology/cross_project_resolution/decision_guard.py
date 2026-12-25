"""Keep decisions that match records of two projects out of every merge path.

A merge archives the retired record into its keeper. Across projects that would
write another project's rows, so a cross-project decision is linked, never
merged (see ``cross_project_resolution.links``). This module imports nothing from
the resolution services, so their merge paths can call it without a cycle.
"""

from __future__ import annotations

from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError


def is_cross_project_decision(decision: EntityResolutionDecision) -> bool:
    return decision.source_kind == CROSS_PROJECT_LINK_SOURCE_KIND


def refuse_merge(decision: EntityResolutionDecision) -> None:
    """A merge path was handed a cross-project decision: refuse, naming the link path."""

    if is_cross_project_decision(decision):
        raise InvalidResolutionDecisionError(
            "this decision matches records of two projects, which are linked, never merged; "
            "accept it on its own with accept_resolution_decision to create the link"
        )


def refuse_batch_review(decision: EntityResolutionDecision) -> None:
    """A batch import named a cross-project decision: refuse it, accept or reject."""

    if is_cross_project_decision(decision):
        raise InvalidResolutionDecisionError(
            f"decision {decision.id} matches records of two projects; review it in the "
            "resolution queue, where accepting it links the records"
        )


__all__ = ["is_cross_project_decision", "refuse_batch_review", "refuse_merge"]
