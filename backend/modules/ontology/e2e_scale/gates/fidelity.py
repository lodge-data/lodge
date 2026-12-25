"""Resolution fidelity checks for ontology E2E scale gates."""

from __future__ import annotations

from typing import Any


def resolution_fidelity_failures(validation: dict[str, Any]) -> list[str]:
    if not validation.get("enabled"):
        return []
    failures: list[str] = []
    split_groups = int(validation.get("split_hard_identifier_groups") or 0)
    canonical_conflicts = int(
        validation.get("canonical_hard_identifier_conflicts") or 0
    )
    if split_groups:
        failures.append(
            "current resolution fidelity has "
            f"{split_groups} split hard-identifier group(s)"
        )
    if canonical_conflicts:
        failures.append(
            "current resolution fidelity has "
            f"{canonical_conflicts} canonical hard-identifier conflict(s)"
        )
    split_auto_groups = int(validation.get("split_probabilistic_auto_groups") or 0)
    overmerged_review_groups = int(
        validation.get("overmerged_probabilistic_review_groups") or 0
    )
    cross_group_clusters = int(
        validation.get("cross_group_probabilistic_canonical_clusters") or 0
    )
    if split_auto_groups:
        failures.append(
            "current resolution fidelity has "
            f"{split_auto_groups} split probabilistic auto-merge group(s)"
        )
    if overmerged_review_groups:
        failures.append(
            "current resolution fidelity has "
            f"{overmerged_review_groups} overmerged probabilistic review group(s)"
        )
    if cross_group_clusters:
        failures.append(
            "current resolution fidelity has "
            f"{cross_group_clusters} cross-group probabilistic canonical cluster(s)"
        )
    unmerged_pseudonym_groups = int(
        validation.get("unmerged_pseudonym_author_groups") or 0
    )
    degenerate_pseudonym_groups = int(
        validation.get("degenerate_name_pseudonym_author_groups") or 0
    )
    merged_probabilistic_pseudonym_groups = int(
        validation.get("merged_probabilistic_pseudonym_groups") or 0
    )
    if unmerged_pseudonym_groups:
        failures.append(
            "current resolution fidelity has "
            f"{unmerged_pseudonym_groups} unmerged pseudonym author group(s); "
            "hard-identifier pseudonym recall must merge every group"
        )
    if degenerate_pseudonym_groups:
        failures.append(
            "current resolution fidelity has "
            f"{degenerate_pseudonym_groups} pseudonym author group(s) without "
            "fully distinct member names; the pseudonym fixture shape regressed"
        )
    if merged_probabilistic_pseudonym_groups:
        failures.append(
            "current resolution fidelity has "
            f"{merged_probabilistic_pseudonym_groups} merged probabilistic pseudonym "
            "group(s); weak-identifier-only pairs with disjoint names must not merge"
        )
    return failures


__all__ = ["resolution_fidelity_failures"]
