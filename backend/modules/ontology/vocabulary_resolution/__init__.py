"""Retrieval-governed ontology vocabulary resolution."""

from backend.modules.ontology.vocabulary_resolution.service import (
    FIELD_CONFIDENCE_THRESHOLD,
    KIND_ENTITY_PROPERTY,
    KIND_ENTITY_TYPE,
    KIND_RELATIONSHIP_PROPERTY,
    KIND_RELATIONSHIP_TYPE,
    RELATIONSHIP_CONFIDENCE_THRESHOLD,
    ResolutionCandidate,
    ResolutionResult,
    normalize_surface,
    resolve_entity_type_surface,
    resolve_property_surface,
    resolve_relationship_property_surface,
    resolve_relationship_surface,
)
from backend.modules.ontology.vocabulary_resolution.storage import (
    RawObservationInput,
    SourceWatcherInput,
    record_raw_observation,
    upsert_source_watcher,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    DEFAULT_TYPE_EMBEDDING_THRESHOLD,
    TypeEmbeddingContext,
    project_type_embedding_context,
)

__all__ = [
    "DEFAULT_TYPE_EMBEDDING_THRESHOLD",
    "FIELD_CONFIDENCE_THRESHOLD",
    "KIND_ENTITY_PROPERTY",
    "KIND_RELATIONSHIP_PROPERTY",
    "KIND_ENTITY_TYPE",
    "KIND_RELATIONSHIP_TYPE",
    "RELATIONSHIP_CONFIDENCE_THRESHOLD",
    "RawObservationInput",
    "ResolutionCandidate",
    "ResolutionResult",
    "SourceWatcherInput",
    "TypeEmbeddingContext",
    "normalize_surface",
    "project_type_embedding_context",
    "record_raw_observation",
    "resolve_entity_type_surface",
    "resolve_property_surface",
    "resolve_relationship_property_surface",
    "resolve_relationship_surface",
    "upsert_source_watcher",
]
