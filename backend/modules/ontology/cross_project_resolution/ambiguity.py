"""One source record denotes at most one record of the other project.

A ``same_entity`` verdict is evidence of identity only when it singles one target
out. When a source record has two or more targets the adjudicator calls
``same_entity`` (for example eight roster people who share its name and nothing
else), the verdicts cannot all be right and nothing in them says which one is,
so none of them may be applied by a machine. Those pairs wait in the source
project's review queue, each naming the targets it competes with.

A source's competing targets are, besides the run's other ``same_entity``
verdicts, the targets it already holds: a live link of the run's link type
(made by a run or by a person) and an open review proposal whose predicted
outcome is ``same_entity``. A source in a SQL block too large to expand was not
compared with every target sharing that block's key, so it is never linked
automatically either.

:func:`held_targets` reads both holdings in the caller's branch scope: links
through the branch overlay, decisions of the branch itself (the ambient scope of
an ORM select).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    AUTO_APPLIED_DISPOSITION,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.ontology.cross_project_resolution.links import (
    LINK_TYPE_KEY,
    SAME_ENTITY_OUTCOME,
    TARGET_PROJECT_KEY,
)
from backend.modules.ontology.resolution.helpers import tenant_filter

Pair = tuple[uuid.UUID, uuid.UUID]

#: ``prediction_metadata`` keys of a pair held for review because it is ambiguous.
COMPETING_TARGETS_KEY = "competing_target_ids"
HELD_FOR_REVIEW_KEY = "held_for_review"
AMBIGUOUS_TARGET = "ambiguous_target"
#: The source shared a blocking key with more targets than blocking expands.
OVERSIZED_BLOCK = "oversized_block"


@dataclass
class Holdings:
    """What a project's records already hold of one link type into one target project."""

    links: dict[Pair, list[EntityRelationship]] = field(default_factory=dict)
    #: Closed decisions a run wrote when it linked the pair itself.
    machine_links: dict[Pair, EntityResolutionDecision] = field(default_factory=dict)
    #: Open review proposals predicted ``same_entity``.
    proposals: dict[Pair, EntityResolutionDecision] = field(default_factory=dict)

    def held_pairs(self) -> list[Pair]:
        """Every pair a source already holds: a live link or an open ``same_entity`` proposal."""

        return [*self.links, *self.proposals]


def _is_machine_link_decision(decision: EntityResolutionDecision) -> bool:
    """A run linked this pair itself; no person decided it."""

    return (
        decision.status == RESOLUTION_DECISION_REJECTED
        and decision.protected
        and decision.resolution_disposition == AUTO_APPLIED_DISPOSITION
        and decision.resolved_outcome == SAME_ENTITY_OUTCOME
    )


def held_targets(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    target_project_id: uuid.UUID,
    link_name: str,
) -> Holdings:
    """The project's links of ``link_name`` and the decisions that bear on them."""

    holdings = Holdings()
    links = session.exec(
        tenant_filter(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project_id,
                col(EntityRelationship.relationship_type) == link_name,
                col(EntityRelationship.to_entity_project_id) == target_project_id,
            ),
            EntityRelationship,
            tenant_id,
        )
    ).all()
    for link in links:
        holdings.links.setdefault((link.from_entity_id, link.to_entity_id), []).append(link)
    metadata = EntityResolutionDecision.prediction_metadata
    decisions = session.exec(
        tenant_filter(
            select(EntityResolutionDecision).where(
                col(EntityResolutionDecision.project_id) == project_id,
                col(EntityResolutionDecision.source_kind) == CROSS_PROJECT_LINK_SOURCE_KIND,
                col(EntityResolutionDecision.status).in_(
                    (RESOLUTION_DECISION_PROPOSED, RESOLUTION_DECISION_REJECTED)
                ),
                metadata[LINK_TYPE_KEY].astext == link_name,
                metadata[TARGET_PROJECT_KEY].astext == str(target_project_id),
            ),
            EntityResolutionDecision,
            tenant_id,
        )
    ).all()
    for decision in decisions:
        if decision.source_entity_id is None or decision.candidate_entity_id is None:
            continue
        pair = (decision.source_entity_id, decision.candidate_entity_id)
        if decision.status == RESOLUTION_DECISION_PROPOSED:
            if decision.predicted_outcome == SAME_ENTITY_OUTCOME:
                holdings.proposals[pair] = decision
        elif _is_machine_link_decision(decision):
            holdings.machine_links[pair] = decision
    return holdings


def targets_by_source(pairs: Iterable[Pair]) -> dict[uuid.UUID, set[uuid.UUID]]:
    by_source: dict[uuid.UUID, set[uuid.UUID]] = {}
    for source, target in pairs:
        by_source.setdefault(source, set()).add(target)
    return by_source


def ambiguous_target_metadata(competing: list[uuid.UUID]) -> dict[str, Any]:
    """The ``prediction_metadata`` of a pair held for review beside ``competing`` targets."""

    return {
        HELD_FOR_REVIEW_KEY: AMBIGUOUS_TARGET,
        COMPETING_TARGETS_KEY: [str(target) for target in competing],
    }


def competing_targets(
    pair: Pair, *, candidates: dict[uuid.UUID, set[uuid.UUID]]
) -> list[uuid.UUID]:
    """The source's other ``same_entity`` targets, in a stable order."""

    source, target = pair
    return sorted(candidates.get(source, set()) - {target})


__all__ = [
    "AMBIGUOUS_TARGET",
    "COMPETING_TARGETS_KEY",
    "HELD_FOR_REVIEW_KEY",
    "Holdings",
    "OVERSIZED_BLOCK",
    "competing_targets",
    "held_targets",
    "ambiguous_target_metadata",
    "targets_by_source",
]
