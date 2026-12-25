"""Operator-reviewed schema refiner.

Reads a project's type definitions, asks the configured LLM to apply the
rigidity / two-layer / facet doctrine, and proposes a categorical
restructuring the operator reviews and approves. ``apply`` writes only the
approved set in a project-agnostic, provenance-stamped pass.
"""

from __future__ import annotations

from backend.modules.ontology.schema_refiner.proposal import (
    DISPOSITION_DEMOTE,
    DISPOSITION_OPERATIONAL,
    DISPOSITION_WORLD,
    DISPOSITIONS,
    EntityTypeProposal,
    ProposalShapeError,
    RefinementProposal,
    RelationshipConsolidation,
    entity_type_from_mapping,
    proposal_from_mapping,
    relationship_consolidation_from_mapping,
)
from backend.modules.ontology.schema_refiner.service import (
    PROVENANCE,
    ApplyResult,
    EntityTypeOutcome,
    RelationshipOutcome,
    apply,
    propose,
)
from backend.modules.ontology.schema_refiner.validation import (
    InvalidProposalError,
    validate_proposal,
)

__all__ = [
    "DISPOSITIONS",
    "DISPOSITION_DEMOTE",
    "DISPOSITION_OPERATIONAL",
    "DISPOSITION_WORLD",
    "PROVENANCE",
    "ApplyResult",
    "EntityTypeOutcome",
    "EntityTypeProposal",
    "InvalidProposalError",
    "ProposalShapeError",
    "RefinementProposal",
    "RelationshipConsolidation",
    "RelationshipOutcome",
    "apply",
    "entity_type_from_mapping",
    "propose",
    "proposal_from_mapping",
    "relationship_consolidation_from_mapping",
    "validate_proposal",
]
