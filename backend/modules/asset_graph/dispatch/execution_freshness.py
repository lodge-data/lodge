"""Activity-based expiration for persisted asset-graph executions."""

from datetime import datetime, timedelta, timezone

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus

STALE_RUNNING_TIMEOUT = timedelta(minutes=30)
ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT = timedelta(minutes=5)

MANUAL_ONTOLOGY_RETRY_SOURCES = frozenset(
    {
        "manual_ontology_dashboard",
        "manual_resolution_probe",
    }
)
SENSOR_ONTOLOGY_RETRY_SOURCE = "sensor_ontology_border"
ONTOLOGY_FAST_RECOVERY_SOURCES = frozenset(
    {"pipeline_border", SENSOR_ONTOLOGY_RETRY_SOURCE, *MANUAL_ONTOLOGY_RETRY_SOURCES}
)
ONTOLOGY_RETRY_LEAF_ASSETS = frozenset(
    {
        "entities",
        "tabular_agent_entities",
        "tabular_ontology",
    }
)


def aware_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def is_stale_running_execution(row: AssetGraphExecution, *, now: datetime) -> bool:
    if row.status != AssetGraphExecutionStatus.RUNNING:
        return False
    last_started_at = row.last_started_at or row.updated_at or row.created_at
    if last_started_at is None:
        return True
    timeout = (
        ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT
        if row.source in ONTOLOGY_FAST_RECOVERY_SOURCES
        and row.asset_key in ONTOLOGY_RETRY_LEAF_ASSETS
        else STALE_RUNNING_TIMEOUT
    )
    last_active_at = aware_datetime(last_started_at)
    if row.asset_key in {
        "network_graph_projection",
        "network_graph_projection_operational",
        "network_graph_projection_all",
    }:
        raw_progress = (row.telemetry or {}).get("last_progress_at")
        if isinstance(raw_progress, str):
            try:
                progress_at = aware_datetime(datetime.fromisoformat(raw_progress))
            except ValueError:
                pass
            else:
                # Future or pre-attempt timestamps cannot keep an execution alive.
                if last_active_at <= progress_at <= aware_datetime(now):
                    last_active_at = progress_at
    return last_active_at + timeout <= aware_datetime(now)
