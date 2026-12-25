"""Conditions that limit what a resolution run could find, stated in words.

A terminal status and a decision count do not say when a run was blind to part
of the corpus or merged nothing. Every run read, the admin and MCP route as well
as the workspace agent's detail read, lifts these to a top-level list so no
reader has to know which nested metadata key hides them.
"""

from __future__ import annotations

from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_scope_report import (
    composite_key_scope_warnings,
)


def resolution_run_warnings(run: EntityResolutionRun) -> list[str]:
    counts = dict(run.counts or {})
    warnings: list[str] = []
    if counts.get("activation_gate_blocked"):
        warnings.append(
            "activation gate blocked: this run wrote no accepted merges even though it "
            "reports a terminal status"
        )
    blind = int(counts.get("embedding_ann_blind_entities") or 0)
    if blind:
        warnings.append(
            f"{blind} entities had no embedding, so the ANN frontier never compared them "
            "and their duplicates cannot appear in this run"
        )
    warnings.extend(composite_key_scope_warnings(run.metadata_json))
    return warnings
