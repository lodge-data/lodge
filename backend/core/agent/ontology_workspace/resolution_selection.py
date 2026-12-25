"""Describe the saved resolution policy without treating profile labels as engines."""

from __future__ import annotations

from typing import Any

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import BinaryFSConfig
from backend.modules.ontology.identity_resolution.profiles import resolution_profile_from_metadata


def resolution_selection(row: EntityResolutionContract) -> dict[str, Any]:
    """Report configured stages; model readiness is established separately at preflight."""

    metadata = dict(row.metadata_json or {})
    profile = resolution_profile_from_metadata(metadata, strategy=row.strategy)
    if row.strategy in {"disabled", "deterministic_only"}:
        return {
            "resolution_profile": profile,
            "scoring_method": row.strategy,
            "matching_method": (
                "Resolution disabled"
                if row.strategy == "disabled"
                else "Exact identifiers, composite keys and saved rules"
            ),
            "statistical_scorer": {"enabled": False},
            "categorical_scorer": "none",
            "uncertain_pairs": "unresolved",
        }

    try:
        fs = BinaryFSConfig.from_contract_metadata(metadata)
    except (ValueError, TypeError, AttributeError, OverflowError) as exc:
        return {
            "resolution_profile": profile,
            "scoring_method": "invalid",
            "matching_method": "Resolution configuration needs repair",
            "configuration_error": str(exc),
        }
    if metadata.get("pair_review") == "all":
        return {
            "resolution_profile": profile,
            "scoring_method": "human_review",
            "matching_method": "Blocking finds candidates; people decide every pair",
            "statistical_scorer": {"enabled": False},
            "categorical_scorer": "none",
            "uncertain_pairs": "human_review",
        }
    configured_model = metadata.get("resolution_scoring_method") == "configured_model"
    categorical = "pinned_model" if configured_model else "deployment_M3_or_configured_Codex"
    return {
        "resolution_profile": profile,
        "scoring_method": (
            "fellegi_sunter"
            if fs.enabled
            else "configured_model"
            if configured_model
            else "categorical"
        ),
        "matching_method": (
            "Fellegi-Sunter proposals that order the review queue; it decides nothing"
            if fs.proposes_only
            else "Fellegi-Sunter followed by categorical adjudication"
            if fs.enabled
            else "Configured resolution model"
            if configured_model
            else "Categorical adjudication; scorer availability checked before running"
        ),
        "statistical_scorer": {
            "enabled": fs.enabled,
            **({"configuration": metadata["binary_fs_scorer"]} if fs.enabled else {}),
        },
        "categorical_scorer": categorical,
        "uncertain_pairs": (
            "configured_Codex_judge"
            if row.review_mode == "llm"
            else "contract_thresholds_and_review"
        ),
        "llm_judge_model": metadata.get("llm_judge_model"),
        "unavailable_pinned_model": "hold_run; do not substitute another scorer",
        "unpinned_scorer_note": (
            "Without a served deployment M3, the existing runtime uses the LLM judge "
            "(GPT-6 Luna on an API-billed provider, metered to the tenant) as its primary "
            "categorical adjudicator, even with review_mode=manual. "
            "Confirm its availability, policy and cost before starting. With neither, the "
            "run still starts and sends the pairs it cannot adjudicate to human review."
        ),
    }


def source_resolution_guidance() -> dict[str, Any]:
    """The decisions to make before authoring or running a source's resolution contract."""

    return {
        "per_source": (
            "Inspect source schema, identity grain, trusted IDs, missing/conflicting fields, "
            "existing mapping and type/wildcard contract. Reuse the saved contract when it "
            "fits. Record source/mapping, entity type, contract ID/version, chosen stages, "
            "reason, fallback, coverage, estimated candidate work and budget before running."
        ),
        "exact_identity": (
            "Prefer deterministic_only for trusted entity-unique IDs, correctly scoped "
            "composite keys and approved name rules. Shared names, teams, dates or row IDs "
            "are not automatically cross-source identity. Keep operational/fact grain intact."
        ),
        "structured_statistical": (
            "For sufficiently populated comparable fields and genuinely binary identity, "
            "use an explicitly enabled binary_fs_scorer with named comparisons, validated "
            "thresholds and uncertain-pair routing. A structured_probabilistic profile does "
            "not enable it. Applying its verdicts requires the existing operator "
            "acknowledgement; reuse an approved configuration or obtain that decision, never "
            "forge it. decisions='propose' needs none: FS then only orders the review queue."
        ),
        "semantic": (
            "Use M2 entity embeddings for bounded candidate retrieval and M3 for categorical "
            "same/distinct/specialization/insufficient-context judgments on messy evidence. "
            "M2 similarity is not a merge verdict. Select only a ready governed model from "
            "configured_models; profile labels do not pin or activate a model."
        ),
        "fallback": (
            "Use the configured Codex judge for an explicitly selected, budgeted uncertain "
            "tail, or retain human review. metadata_json.pair_review='all' sends every "
            "candidate to review with no model, and binary_fs_scorer with decisions='propose' "
            "orders that queue without deciding anything; agents may set both. "
            "Unanswerable evidence stays unresolved. A failed "
            "or unavailable pinned model holds the run; do not silently substitute another "
            "model, relax gates, or write custom resolution transforms."
        ),
        "scale": (
            "Estimate records and blocked candidate pairs, embedding coverage, uncertain "
            "tail, latency and inference cost. Use bounded blocking/frontiers, durable worker "
            "batches and checkpoints, not all-pairs matching or one chat call per record. "
            "A small sample is labeled QA, not full-source completion. Do not lower candidate "
            "ceilings to disguise missing coverage. Inspect truncation, blind embeddings, "
            "activation gates and review backlog before claiming completion."
        ),
        "write_path": (
            "Transforms may normalize source fields and expose exact joins. Identity "
            "decisions, canonical merges and survivorship use saved contracts and governed "
            "resolution runs with provenance, review and rollback."
        ),
    }
