"""Public facade for ontology graph fact proposal services."""

from __future__ import annotations

from backend.modules.ontology.graph_facts.crud import (
    get_graph_fact_proposal,
    list_graph_fact_proposals,
    proposal_counts_for_entity,
    relationship_proposals,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.graph_facts.decisions import (
    accept_graph_fact_proposal,
    reject_graph_fact_proposal,
    repair_accepted_graph_fact_proposal,
    supersede_graph_fact_proposal,
)
from backend.modules.ontology.graph_facts.keys import (
    profile_fact_proposal_key,
    relationship_proposal_key,
    stable_graph_fact_proposal_key,
)
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR,
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_PROJECTOR,
    GRAPH_FACT_REVIEW_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_ORDER,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.graph_facts.serialization import (
    proposal_to_dict,
    proposal_to_public_dict,
)
from backend.modules.ontology.graph_facts.types import (
    GraphFactProposalError,
    GraphFactProposalNotFoundError,
    InvalidGraphFactProposalError,
    ProposalUpsertResult,
)

__all__ = [
    "GRAPH_FACT_MANUAL_PROJECTOR",
    "GRAPH_FACT_MANUAL_PROJECTOR_ID",
    "GRAPH_FACT_REVIEW_PROJECTOR",
    "GRAPH_FACT_REVIEW_PROJECTOR_ID",
    "GRAPH_FACT_REVIEW_STAGE_ORDER",
    "GRAPH_FACT_REVIEW_STAGE_STATUSES",
    "GraphFactProposalError",
    "GraphFactProposalNotFoundError",
    "InvalidGraphFactProposalError",
    "ProposalUpsertResult",
    "accept_graph_fact_proposal",
    "get_graph_fact_proposal",
    "list_graph_fact_proposals",
    "profile_fact_proposal_key",
    "proposal_counts_for_entity",
    "proposal_to_dict",
    "proposal_to_public_dict",
    "reject_graph_fact_proposal",
    "repair_accepted_graph_fact_proposal",
    "relationship_proposal_key",
    "relationship_proposals",
    "stable_graph_fact_proposal_key",
    "supersede_graph_fact_proposal",
    "upsert_graph_fact_proposal",
]
