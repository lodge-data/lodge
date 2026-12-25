"""Finish a revision's memberships at activation: close chains, record elections."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_chain_closure import (
    close_revision_merge_chains,
)
from backend.modules.ontology.identity_resolution.revisions.revision_checkpoint import (
    CHECKPOINT_SOURCE_KIND,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_elections import (
    record_revision_elections,
)


def settle_revision_memberships(session: Session, *, revision: EntityGraphRevision) -> int:
    """Close the revision's merge chains, then record its survivor elections.

    Elections are recorded last because chain closure can re-point members, and
    a record taken earlier would name a canonical that is no longer one. A
    checkpoint is skipped: ``create_checkpoint_entity_graph_revision`` already
    carried the elections forward, and recording would rank them afresh.

    Returns how many members chain closure moved.
    """

    moved = close_revision_merge_chains(session, revision=revision)
    if revision.source_kind != CHECKPOINT_SOURCE_KIND:
        record_revision_elections(session, revision=revision)
    return moved


__all__ = ["settle_revision_memberships"]
