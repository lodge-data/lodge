"""Agent responses for tabular mappings and their runs."""

from typing import Any

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import TabularOntologyMappingPurgeRun
from backend.models.tables.tabular_ontology_schemas import committed_counts_unavailable_reason
from backend.modules.ontology.projection.async_runs import run_is_stalled


def _mapping_payload(mapping: TabularOntologyMapping, table: DataTable | None) -> dict[str, Any]:
    return {
        "mapping_id": str(mapping.id),
        "datatable_id": str(mapping.datatable_id),
        "datatable_name": table.display_name if table else None,
        "name": mapping.name,
        "status": mapping.status,
        "version": mapping.version,
        "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
        "aggregation": str((mapping.mapping_config or {}).get("aggregation") or ""),
        "automatic_refresh_paused": mapping.automatic_refresh_paused_at is not None,
    }


def _count_fields(run: TabularOntologyMaterializationRun) -> dict[str, Any]:
    """Run counters; a failed run's are shown only when its ledger certified them.

    A failed run's counters are what it committed before it failed. Without a
    ``ledger`` marker (counting failed, or the run predates the marker) the
    stored 0 is only the column default, so it is withheld with the reason.
    """

    counts = {
        "row_count": run.row_count,
        "entity_count": run.entity_count,
        "relationship_count": run.relationship_count,
        "failed_row_count": run.failed_row_count,
    }
    if run.status != "failed":
        return counts
    reason = committed_counts_unavailable_reason(run.status, run.execution_options)
    if reason is not None:
        return {**dict.fromkeys(counts), "counts_unavailable_reason": reason}
    return {**counts, "counts_note": "Counts are what the run committed before it failed."}


def _run_payload(run: TabularOntologyMaterializationRun) -> dict[str, Any]:
    # These counters reset at each stage; they do not represent whole-run progress.
    payload = {
        "run_id": str(run.id),
        "mapping_id": str(run.mapping_id),
        "status": run.status,
        "stage": run.stage,
        "stage_progress": {
            "processed": run.rows_processed,
            "total": run.rows_total,
            "note": (
                "Counts for the current stage only, not the whole run. A stage "
                "that reports 0 processed is not stalled; check `stalled` and "
                "`lease_expires_at` for liveness."
            ),
        },
        **_count_fields(run),
        "failures": run.failures or [],
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "lease_expires_at": (run.lease_expires_at.isoformat() if run.lease_expires_at else None),
        "cancel_requested_at": (
            run.cancel_requested_at.isoformat() if run.cancel_requested_at else None
        ),
        "stalled": run_is_stalled(run),
    }
    if run.error:
        payload["error"] = run.error
    return payload


def _purge_run_payload(run: TabularOntologyMappingPurgeRun) -> dict[str, Any]:
    payload = {
        "run_id": str(run.id),
        "mapping_id": str(run.mapping_id),
        "mapping_name": run.mapping_name,
        "datatable_id": str(run.datatable_id),
        "dry_run": run.dry_run,
        "scope": run.scope,
        "preview_run_id": str(run.preview_run_id) if run.preview_run_id else None,
        "status": run.status,
        "stage": run.stage,
        "counts": run.counts,
        "progress": run.progress,
        "cancel_requested_at": (
            run.cancel_requested_at.isoformat() if run.cancel_requested_at else None
        ),
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }
    if run.error:
        payload["error"] = run.error
    return payload
