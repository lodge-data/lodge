"""Public facade for inferred relationship projectors."""

from __future__ import annotations

from backend.modules.ontology.inferred_relationships.adapter import (
    ActiveAgentRelationshipInferenceAdapter,
)
from backend.modules.ontology.inferred_relationships.contracts import (
    INFERRED_RELATIONSHIP_PROJECTOR_KEY,
    INFERRED_RELATIONSHIP_PROJECTOR_STAGE,
    InferredRelationshipProjectionSummary,
    InvalidRelationshipInferenceOutput,
    RelationshipInferenceAdapter,
    RelationshipInferenceCandidate,
    RelationshipInferenceResult,
    RelationshipInferenceUnavailable,
)
from backend.modules.ontology.inferred_relationships.payloads import (
    parse_relationship_inference_output,
)
from backend.modules.ontology.inferred_relationships.projector_registry import (
    INFERRED_RELATIONSHIP_PROJECTOR,
)
from backend.modules.ontology.inferred_relationships.proposals import (
    inferred_relationship_projector_id,
    inferred_relationship_proposal_key,
    inferred_relationship_write_scope,
)
from backend.modules.ontology.inferred_relationships.stage import (
    run_inferred_relationship_projection_stage,
)

__all__ = [
    "INFERRED_RELATIONSHIP_PROJECTOR",
    "INFERRED_RELATIONSHIP_PROJECTOR_KEY",
    "INFERRED_RELATIONSHIP_PROJECTOR_STAGE",
    "ActiveAgentRelationshipInferenceAdapter",
    "InferredRelationshipProjectionSummary",
    "InvalidRelationshipInferenceOutput",
    "RelationshipInferenceAdapter",
    "RelationshipInferenceCandidate",
    "RelationshipInferenceResult",
    "RelationshipInferenceUnavailable",
    "inferred_relationship_projector_id",
    "inferred_relationship_proposal_key",
    "inferred_relationship_write_scope",
    "parse_relationship_inference_output",
    "run_inferred_relationship_projection_stage",
]
