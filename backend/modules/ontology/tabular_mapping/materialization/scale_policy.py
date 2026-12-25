"""Automatic execution policy for large tabular materializations."""

from __future__ import annotations

from typing import Any, Mapping

from backend.modules.ontology.tabular_mapping.common import MappingValidation

LARGE_MATERIALIZATION_ROWS = 50_000
LARGE_RUN_POLICY_VERSION = "large_tabular_materialization_v1"


def large_materialization_policy(
    validation: MappingValidation,
    *,
    row_count: int,
    mapping_config: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the deterministic admission decision for one materialization.

    The threshold selects bounded implementations only. It never changes the
    requested output modes: an explicit property request still emits property
    rows and an inline profile request still completes profiles before the run
    is marked complete.
    """

    requested_property_mode = validation.property_provenance_mode
    requested_profile_mode = validation.profile_consolidation_mode
    large = row_count >= LARGE_MATERIALIZATION_ROWS
    effective_property_mode = requested_property_mode
    effective_profile_mode = requested_profile_mode
    return {
        "version": LARGE_RUN_POLICY_VERSION,
        "admitted": True,
        "large_run": large,
        "row_count": max(0, int(row_count)),
        "threshold_rows": LARGE_MATERIALIZATION_ROWS,
        "requested": {
            "property_provenance_mode": requested_property_mode,
            "profile_consolidation_mode": requested_profile_mode,
        },
        "effective": {
            "property_provenance_mode": effective_property_mode,
            "profile_consolidation_mode": effective_profile_mode,
        },
        "overrides": {"property_provenance_mode": False, "profile_consolidation_mode": False},
        "implementations": {
            "property_provenance": (
                "set_based_spill" if requested_property_mode == "property" else "bounded_batch"
            ),
            "profile_consolidation": "paged_resumable" if large else "bounded_batch",
        },
        "fidelity": {
            "source_evidence": "complete_row_contribution",
            "property_provenance": "configured_mode",
            "profiles": "configured_mode",
        },
        "reason": (
            "large-run policy selected bounded set-based provenance and paged profiles"
            if large
            else "below large-run threshold; configured modes retained"
        ),
        "explicit_request": {
            "property_provenance_mode": "property_provenance_mode" in mapping_config,
            "profile_consolidation_mode": "profile_consolidation_mode" in mapping_config,
        },
    }


def optimize_large_materialization(
    validation: MappingValidation,
    *,
    row_count: int,
    mapping_config: Mapping[str, Any],
) -> MappingValidation:
    """Select an implementation without changing the validated contract."""

    large_materialization_policy(validation, row_count=row_count, mapping_config=mapping_config)
    return validation


__all__ = [
    "LARGE_MATERIALIZATION_ROWS",
    "LARGE_RUN_POLICY_VERSION",
    "large_materialization_policy",
    "optimize_large_materialization",
]
