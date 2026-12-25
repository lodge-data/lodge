"""Project-scoped ontology view and maintenance helpers."""

from __future__ import annotations

from backend.modules.ontology.project_ontology.extension import (
    EffectiveOntology,
    ResolvedType,
    effective_ontology,
    effective_ontology_schema,
)

__all__ = [
    "EffectiveOntology",
    "ResolvedType",
    "effective_ontology",
    "effective_ontology_schema",
]
