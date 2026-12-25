"""Retract links a run applied to a source record that does not single out one target.

Before the ambiguity guard (``ambiguity``), a run linked every confident
``same_entity`` pair, so one source record could be linked to several records of
the other project that merely share its name. A retraction finds every link of
one link type that

* a run applied itself (its decision is ``auto_applied``; a person's link, and a
  link added by hand, is never retracted), and
* whose source record holds, or is proposed for, another target of that link
  type: the pairs the guard now holds for review.

Each such link is removed through the branch deletion path the relationship
delete route uses (``record_branch_deletion``): on Main the edge is deleted, on a
branch a Main edge is tombstoned and a branch edge dropped, and the endpoint
stamp triggers keep inbound-link accounting right. Its decision is reopened as a
``proposed`` decision in the review queue naming the competing targets, exactly
as the guard records an ambiguous pair, so a later run leaves it for a person
instead of linking it again.

Everything is read and written in the caller's branch scope: links through the
branch overlay, decisions of the branch itself.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.modules.ontology.cross_project_resolution.ambiguity import (
    ambiguous_target_metadata,
    competing_targets,
    held_targets,
    targets_by_source,
)
from backend.modules.ontology.cross_project_resolution.links import reopen_for_review
from backend.modules.project_branches.copy_on_write import record_branch_deletion

RETRACTION_SOURCE = "cross_project_ambiguous_link_retraction"


@dataclass(frozen=True)
class Retraction:
    """One machine-applied pair to unlink, with the targets it competes with."""

    decision: EntityResolutionDecision
    links: list[EntityRelationship]
    competing_target_ids: list[uuid.UUID]


def plan_retractions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    target_project_id: uuid.UUID,
    link_name: str,
) -> list[Retraction]:
    """Every machine-applied link of ``link_name`` whose source holds another target."""

    holdings = held_targets(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        target_project_id=target_project_id,
        link_name=link_name,
    )
    held = targets_by_source(holdings.held_pairs())
    retractions = []
    for pair, decision in sorted(holdings.machine_links.items()):
        links = holdings.links.get(pair)
        competing = competing_targets(pair, candidates=held)
        if links and competing:
            retractions.append(
                Retraction(decision=decision, links=links, competing_target_ids=competing)
            )
    return retractions


def apply_retractions(
    session: Session, retractions: list[Retraction], *, actor_id: uuid.UUID | None
) -> None:
    """Remove each link and reopen its decision for review, in the caller's transaction."""

    for retraction in retractions:
        for link in retraction.links:
            record_branch_deletion(
                session,
                link,
                resource_kind="relationship",
                display_name=link.relationship_type,
                extra_details={"source": RETRACTION_SOURCE},
                actor_id=actor_id,
            )
        decision = retraction.decision
        reopen_for_review(
            decision,
            metadata={
                **(decision.prediction_metadata or {}),
                **ambiguous_target_metadata(retraction.competing_target_ids),
            },
        )
    session.flush()


__all__ = ["RETRACTION_SOURCE", "Retraction", "apply_retractions", "plan_retractions"]
