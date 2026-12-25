"""Resolver for raw extraction vocabulary against governed ontology registries.

The crawler-facing contract is intentionally open-world: extracted fields and
predicates are observations, not schema mutations. This module retrieves a tiny
candidate set from the existing registry and either resolves with a confidence
gate or stores the observation for governance review.

Implementation lives in sibling submodules (split by resolution kind); this
module re-exports the public surface plus the internal names other
vocabulary_resolution submodules import directly from ``.service``.
"""

from __future__ import annotations

from backend.modules.ontology.vocabulary_resolution.entity_type_resolution import (
    resolve_entity_type_surface,
)
from backend.modules.ontology.vocabulary_resolution.property_resolution import (
    resolve_property_surface,
    resolve_relationship_property_surface,
)
from backend.modules.ontology.vocabulary_resolution.relationship_resolution import (
    resolve_relationship_surface,
)
from backend.modules.ontology.vocabulary_resolution.resolution_helpers import (
    normalize_surface,
)
from backend.modules.ontology.vocabulary_resolution.resolution_models import (
    FIELD_CONFIDENCE_THRESHOLD,
    KIND_ENTITY_PROPERTY,
    KIND_ENTITY_TYPE,
    KIND_RELATIONSHIP_PROPERTY,
    KIND_RELATIONSHIP_TYPE,
    RELATIONSHIP_CONFIDENCE_THRESHOLD,
    ResolutionCandidate,
    ResolutionKind,
    ResolutionResult,
)

__all__ = [
    "FIELD_CONFIDENCE_THRESHOLD",
    "KIND_ENTITY_PROPERTY",
    "KIND_RELATIONSHIP_PROPERTY",
    "KIND_ENTITY_TYPE",
    "KIND_RELATIONSHIP_TYPE",
    "RELATIONSHIP_CONFIDENCE_THRESHOLD",
    "ResolutionCandidate",
    "ResolutionKind",
    "ResolutionResult",
    "normalize_surface",
    "resolve_entity_type_surface",
    "resolve_property_surface",
    "resolve_relationship_property_surface",
    "resolve_relationship_surface",
]
