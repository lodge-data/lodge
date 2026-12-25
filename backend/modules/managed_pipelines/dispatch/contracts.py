"""Shared dispatch contracts for managed-pipeline schedulers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ManagedPipelineDispatchSummary:
    advanced_runs: int
    dispatched_runs: int
    failed_runs: int
    triggers_scanned: int = 0
    triggers_due: int = 0


# JSONB keys the connector-completion dispatcher writes into
# ``ManagedPipelineRun.input_fingerprints``. Renaming a value here
# silently breaks the admin sync-runs endpoint, which reads the
# second key back to join each IngestionJob to the runs it triggered.
FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID = "completed_connector_id"
FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID = "completed_ingestion_job_id"
