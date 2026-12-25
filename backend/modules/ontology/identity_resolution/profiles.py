"""Layered identity-resolution operating profiles.

Profiles configure extraction/linking cost and quality posture. They do not
replace contract strategy: merge authority still lives in contract validators
and revision activation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC = "structured_deterministic"
RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC = "structured_probabilistic"
RESOLUTION_PROFILE_HYBRID_SEMANTIC = "hybrid_semantic"
RESOLUTION_PROFILE_AGENTIC_COMPREHENSIVE = "agentic_comprehensive"
RESOLUTION_PROFILE_METADATA_KEY = "resolution_profile"


@dataclass(frozen=True)
class ResolutionLayer:
    name: str
    role: str
    cost: str
    deterministic: bool
    writes: tuple[str, ...]


@dataclass(frozen=True)
class ResolutionProfile:
    name: str
    display_name: str
    cost_tier: str
    latency_tier: str
    quality_posture: str
    description: str
    layers: tuple[ResolutionLayer, ...]
    tradeoffs: tuple[str, ...]


_DETERMINISTIC_LAYERS = (
    ResolutionLayer(
        name="source_identifiers",
        role="Extract exact source IDs, hard identifiers, and source-defined composite keys.",
        cost="low",
        deterministic=True,
        writes=("entity_identifier_claims", "ontology_entity_contributions"),
    ),
    ResolutionLayer(
        name="contract_validators",
        role="Apply hard-ID, cannot-link, activation-gate, and revision policies.",
        cost="low",
        deterministic=True,
        writes=("entity_resolution_runs", "entity_graph_revisions"),
    ),
)

_SPLINK_LAYER = ResolutionLayer(
    name="splink_probabilistic_linkage",
    role="Generate scalable structured candidate scores inside contract-defined blocks.",
    cost="medium",
    deterministic=False,
    writes=("entity_resolution_candidates", "entity_resolution_runs"),
)

_LLM_AMBIGUOUS_LAYER = ResolutionLayer(
    name="llm_ambiguous_extraction_linking",
    role=(
        "Use LLMs for messy document evidence, semantic candidate linking, and "
        "ambiguous cases after cheaper layers narrow the search space."
    ),
    cost="high",
    deterministic=False,
    writes=(
        "entity_identifier_claims",
        "ontology_entity_contributions",
        "entity_resolution_candidates",
    ),
)

_AGENTIC_LAYER = ResolutionLayer(
    name="agentic_document_workflow",
    role=(
        "Use the existing agentic system for deep document reading, ontology mapping, "
        "candidate linking, explanations, and QA investigations."
    ),
    cost="premium",
    deterministic=False,
    writes=(
        "entity_identifier_claims",
        "ontology_entity_contributions",
        "entity_resolution_candidates",
    ),
)

RESOLUTION_PROFILES: dict[str, ResolutionProfile] = {
    RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC: ResolutionProfile(
        name=RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC,
        display_name="Structured deterministic",
        cost_tier="lowest",
        latency_tier="fastest",
        quality_posture="highest precision when hard identifiers exist",
        description=(
            "Use source IDs, hard identifiers, and composite keys only. Best for governed "
            "tables and fact rows; weak for messy documents without identifiers."
        ),
        layers=_DETERMINISTIC_LAYERS,
        tradeoffs=(
            "Very low cost and reproducible.",
            "Will leave unstructured or identifier-poor entities unresolved.",
            "No semantic LLM linking.",
        ),
    ),
    RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC: ResolutionProfile(
        name=RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC,
        display_name="Structured probabilistic",
        cost_tier="low",
        latency_tier="fast",
        quality_posture="good recall for structured fields with bounded candidates",
        description=(
            "Use deterministic evidence plus Splink scoring over structured fields. Best "
            "when sources already expose names, affiliations, IDs, dates, and other columns."
        ),
        layers=(*_DETERMINISTIC_LAYERS, _SPLINK_LAYER),
        tradeoffs=(
            "Scales cleanly through blocking and aggregate-first candidate storage.",
            "Does not understand document semantics beyond extracted fields.",
            "Needs high-quality source fields before scoring is meaningful.",
        ),
    ),
    RESOLUTION_PROFILE_HYBRID_SEMANTIC: ResolutionProfile(
        name=RESOLUTION_PROFILE_HYBRID_SEMANTIC,
        display_name="Hybrid semantic",
        cost_tier="medium",
        latency_tier="moderate",
        quality_posture="balanced cost and semantic recall",
        description=(
            "Run deterministic extraction and Splink first, then use LLMs for ambiguous "
            "document extraction/linking and semantic evidence where they add signal."
        ),
        layers=(*_DETERMINISTIC_LAYERS, _SPLINK_LAYER, _LLM_AMBIGUOUS_LAYER),
        tradeoffs=(
            "Best default for mixed structured and unstructured corpora.",
            "LLM spend is bounded by retrieval and uncertainty routing.",
            "Still requires contract validators before any canonical merge.",
        ),
    ),
    RESOLUTION_PROFILE_AGENTIC_COMPREHENSIVE: ResolutionProfile(
        name=RESOLUTION_PROFILE_AGENTIC_COMPREHENSIVE,
        display_name="Agentic comprehensive",
        cost_tier="highest",
        latency_tier="slowest",
        quality_posture="highest semantic extraction and linking effort",
        description=(
            "Use the existing agentic workflow broadly for document extraction, ontology "
            "mapping, candidate linking, explanations, and QA. Contract validators remain "
            "the merge authority."
        ),
        layers=(*_DETERMINISTIC_LAYERS, _SPLINK_LAYER, _LLM_AMBIGUOUS_LAYER, _AGENTIC_LAYER),
        tradeoffs=(
            "Best for clients who need maximum semantic coverage from messy documents.",
            "Most expensive and slowest profile.",
            "Requires strict budgets, provenance, and revision rollback controls.",
        ),
    ),
}


def normalize_resolution_profile(value: str | None) -> str:
    profile = (value or "").strip().lower()
    if not profile:
        return RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC
    if profile not in RESOLUTION_PROFILES:
        raise InvalidResolutionContractError(f"unknown resolution_profile: {value!r}")
    return profile


def default_resolution_profile_for_strategy(strategy: str) -> str:
    if strategy in {RESOLUTION_STRATEGY_DISABLED, RESOLUTION_STRATEGY_DETERMINISTIC_ONLY}:
        return RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC
    return RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC


def resolution_profile_from_metadata(
    metadata_json: dict[str, Any] | None,
    *,
    strategy: str,
) -> str:
    metadata = dict(metadata_json or {})
    raw = metadata.get(RESOLUTION_PROFILE_METADATA_KEY)
    if raw is None:
        return default_resolution_profile_for_strategy(strategy)
    return normalize_resolution_profile(str(raw))


def metadata_with_resolution_profile(
    metadata_json: dict[str, Any] | None,
    *,
    resolution_profile: str,
) -> dict[str, Any]:
    metadata = dict(metadata_json or {})
    metadata[RESOLUTION_PROFILE_METADATA_KEY] = normalize_resolution_profile(resolution_profile)
    return metadata


def resolution_profile_manifest(profile_name: str) -> dict[str, Any]:
    profile = RESOLUTION_PROFILES[normalize_resolution_profile(profile_name)]
    return {
        "name": profile.name,
        "display_name": profile.display_name,
        "cost_tier": profile.cost_tier,
        "latency_tier": profile.latency_tier,
        "quality_posture": profile.quality_posture,
        "description": profile.description,
        "merge_authority": "entity_resolution_contract_and_graph_revision_activation",
        "single_write_path": [
            "ontology_contributions",
            "entity_identifier_claims",
            "entity_resolution_candidates",
            "entity_graph_revisions",
            "canonical_entities_read_model",
        ],
        "layers": [
            {
                "name": layer.name,
                "role": layer.role,
                "cost": layer.cost,
                "deterministic": layer.deterministic,
                "writes": list(layer.writes),
            }
            for layer in profile.layers
        ],
        "tradeoffs": list(profile.tradeoffs),
    }
