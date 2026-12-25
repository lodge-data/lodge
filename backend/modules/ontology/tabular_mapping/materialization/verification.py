"""Run-level verification evidence without rewriting unchanged output facts."""

from __future__ import annotations

from typing import Any

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun


def materialization_verification_basis(
    run: TabularOntologyMaterializationRun, *, failure_count: int
) -> dict[str, Any]:
    """Describe what terminal success certifies, not a premature completion stamp.

    Workers publish intermediate projection metadata before their fenced terminal
    commit. A verifier must check this run's completed status and use its actual
    completed_at; a failed attempt never advances the mapping's last verification.
    """
    delta = (run.execution_options or {}).get("input_delta") or {}
    incremental = delta.get("selection_mode") in {
        "new_identities",
        "affected_identities",
        "direct_identities",
        "indexed_identities",
    }
    basis = {
        "run_id": str(run.id),
        "mapping_id": str(run.mapping_id),
        "source_transaction_id": (
            str(run.source_transaction_id) if run.source_transaction_id is not None else None
        ),
        "schema_fingerprint": run.schema_fingerprint,
        "scope": "mapping_snapshot" if failure_count == 0 else "partial_outputs",
        "method": "transaction_delta" if incremental else "full_reconciliation",
        "baseline_run_id": delta.get("baseline_run_id") if incremental else None,
        "entity_baseline_run_id": delta.get("entity_baseline_run_id"),
        "baseline_source_transaction_id": (
            delta.get("from_transaction_id") if incremental else None
        ),
        "activation": "run.status=completed; verified_at=run.completed_at",
    }
    recovery = (run.execution_options or {}).get("bounded_recovery")
    if isinstance(recovery, dict):
        if recovery.get("version") == 2 and recovery.get("kind") == "source_timeline":
            basis["method"] = "source_verified_output_recovery"
        else:
            basis["method"] = "retained_output_recovery"
            basis["retained_checkpoint_run_id"] = recovery.get("checkpoint_run_id")
    return basis
