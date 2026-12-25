"""Shared types and projector registration for graph fact proposals."""

from __future__ import annotations

from dataclasses import dataclass

from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal


class GraphFactProposalError(ValueError):
    """Base class for graph fact proposal failures."""


class GraphFactProposalNotFoundError(GraphFactProposalError):
    """Raised when a proposal is not visible in the caller's tenant."""


class InvalidGraphFactProposalError(GraphFactProposalError):
    """Raised when a proposal is malformed or cannot transition."""


@dataclass(frozen=True)
class ProposalUpsertResult:
    """Result of upserting a proposal.

    ``suppressed`` is true when a previous rejected or accepted decision already
    covers the same stable proposal key, so callers must not enqueue a duplicate
    review item.
    """

    proposal: OntologyGraphFactProposal
    created: bool
    suppressed: bool = False


__all__ = [
    "GraphFactProposalError",
    "GraphFactProposalNotFoundError",
    "InvalidGraphFactProposalError",
    "ProposalUpsertResult",
]
