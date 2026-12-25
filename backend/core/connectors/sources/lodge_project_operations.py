"""Project-scoped Lodge operations monitor connector."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar, Optional

from sqlmodel import Session, col, select

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import CONNECTOR_SYNC_JOB_TYPE, IngestionJob
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode

_DEFAULT_LOOKBACK_DAYS = 14
_MAX_LOOKBACK_DAYS = 365
_DEFAULT_STALE_AFTER_HOURS = 24
_MAX_STALE_AFTER_HOURS = 24 * 90
_OUTPUT_NODE_TYPES = {
    "connector_sync",
    "datatable_materialization",
    "stream_analytics",
    "function_run",
    "agent_run",
}


class LodgeProjectOperationsConfigError(ValueError):
    """Operator-supplied project operations config is invalid."""


def _bounded_int(raw: Any, *, field_name: str, default: int, minimum: int, maximum: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise LodgeProjectOperationsConfigError(
            f"config.{field_name} must be an integer between {minimum} and {maximum}"
        )
    if raw < minimum or raw > maximum:
        raise LodgeProjectOperationsConfigError(
            f"config.{field_name} must be between {minimum} and {maximum}"
        )
    return raw


def _parse_bool(raw: Any, *, field_name: str, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise LodgeProjectOperationsConfigError(f"config.{field_name} must be a boolean")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _iso(value: datetime | None) -> str | None:
    value = _aware(value)
    return None if value is None else value.isoformat()


def _hours_since(value: datetime | None, *, now: datetime) -> float | None:
    value = _aware(value)
    if value is None:
        return None
    return round(max((now - value).total_seconds(), 0) / 3600, 2)


def _stable_key(*parts: Any) -> str:
    return hashlib.sha256("\0".join(str(part) for part in parts).encode()).hexdigest()


@SourceRegistry.register
class LodgeProjectOperationsSource(Source):
    """Read Lodge project automation health into operator-review tables."""

    connector_type: ClassVar[str] = "lodge_project_operations"
    OUTPUT_KINDS: ClassVar[tuple[SourceOutputKind, ...]] = ("tables",)
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        del config
        return [
            "Project connector runs",
            "Project failed pipeline nodes",
            "Project stale pipelines",
            "Project missing outputs",
            "Project operations review items",
        ]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._lookback_days = _bounded_int(
            config.get("lookback_days"),
            field_name="lookback_days",
            default=_DEFAULT_LOOKBACK_DAYS,
            minimum=1,
            maximum=_MAX_LOOKBACK_DAYS,
        )
        self._stale_after_hours = _bounded_int(
            config.get("stale_after_hours"),
            field_name="stale_after_hours",
            default=_DEFAULT_STALE_AFTER_HOURS,
            minimum=1,
            maximum=_MAX_STALE_AFTER_HOURS,
        )
        self._include_succeeded = _parse_bool(
            config.get("include_succeeded_runs"),
            field_name="include_succeeded_runs",
            default=True,
        )
        self._materialize_tables = _parse_bool(
            config.get("materialize_tables"),
            field_name="materialize_tables",
            default=True,
        )
        self._session_factory: Callable[[], Session] | None = None
        self._connector: ConnectorConfig | None = None
        self._tables: dict[str, list[dict[str, Any]]] = {
            "connector_runs": [],
            "failed_pipeline_nodes": [],
            "stale_automations": [],
            "missing_outputs": [],
            "review_items": [],
        }

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def check_connection(self) -> tuple[bool, Optional[str]]:
        if self._lookback_days < 1 or self._stale_after_hours < 1:
            return False, "Lookback and stale thresholds must be positive."
        return True, None

    def streams(self) -> list[Stream]:
        return [LodgeProjectOperationsStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"lodge_project_operations:{stream.name}"

    async def preview_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        streams: list[Stream],
    ) -> dict[str, Any]:
        del streams
        self.bind_runtime(session_factory=session_factory, connector=connector)
        rows = _collect_operations_tables(
            session_factory=session_factory,
            connector=connector,
            lookback_days=self._lookback_days,
            stale_after_hours=self._stale_after_hours,
            include_succeeded=self._include_succeeded,
        )
        return {
            "status": "ok",
            "records_found": sum(len(table_rows) for table_rows in rows.values()),
            "records_to_process": sum(len(table_rows) for table_rows in rows.values()),
            "records_to_skip": 0,
            "stream_count": 1,
            "stream_names": ["operations_review"],
            "tables": {key: len(value) for key, value in rows.items()},
            "records": rows["review_items"],
            "preview_truncated": False,
        }

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._materialize_tables:
            return {}
        table_specs = {
            "connector_runs": ("Project connector runs", ["job_id"]),
            "failed_pipeline_nodes": ("Project failed pipeline nodes", ["run_node_id"]),
            "stale_automations": ("Project stale pipelines", ["definition_id"]),
            "missing_outputs": ("Project missing outputs", ["run_node_id"]),
            "review_items": ("Project operations review items", ["review_key"]),
        }
        out: dict[str, Any] = {"lodge_project_operations": {"tables": []}}
        for table_key, (display_name, key_columns) in table_specs.items():
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=self._tables.get(table_key) or [],
                display_name=display_name,
                source_path=f"lodge_project_operations:{table_key}",
                key_columns=key_columns,
            )
            if summary:
                out["lodge_project_operations"]["tables"].append(summary)
        self._tables = {key: [] for key in self._tables}
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Lodge Project Operations",
            documentation_url=None,
            config_schema={
                "type": "object",
                "properties": {
                    "lookback_days": {
                        "type": "integer",
                        "default": _DEFAULT_LOOKBACK_DAYS,
                        "minimum": 1,
                        "maximum": _MAX_LOOKBACK_DAYS,
                        "title": "Lookback window",
                        "description": "Days of connector and pipeline run history to inspect.",
                    },
                    "stale_after_hours": {
                        "type": "integer",
                        "default": _DEFAULT_STALE_AFTER_HOURS,
                        "minimum": 1,
                        "maximum": _MAX_STALE_AFTER_HOURS,
                        "title": "Stale after",
                        "description": (
                            "Hours since the last run before an active pipeline needs review."
                        ),
                    },
                    "include_succeeded_runs": {
                        "type": "boolean",
                        "default": True,
                        "title": "Include successful runs",
                        "description": "Include successful connector runs in the recent-run table.",
                    },
                    "materialize_tables": {
                        "type": "boolean",
                        "default": True,
                        "title": "Materialize as DataTables",
                        "description": "Write operations review outputs as inspectable DataTables.",
                    },
                },
            },
            credentials_schema={"type": "object", "properties": {}},
            features={
                "supports_check_connection": True,
                "supports_incremental": True,
                "supports_streaming": True,
                "default_state_mode": "internal",
                "trigger_modes": ["stream", "manual"],
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if isinstance(exc, LodgeProjectOperationsConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )


class LodgeProjectOperationsStream(Stream):
    """Current project automation health review items."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: LodgeProjectOperationsSource) -> None:
        self._source = source
        self.name = "review_items"  # type: ignore[misc]
        self.primary_key = "review_key"  # type: ignore[misc]
        self.cursor_field = "observed_at"  # type: ignore[misc]
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        if self._source._session_factory is None or self._source._connector is None:
            raise LodgeProjectOperationsConfigError("Project operations source is not bound")
        rows = _collect_operations_tables(
            session_factory=self._source._session_factory,
            connector=self._source._connector,
            lookback_days=self._source._lookback_days,
            stale_after_hours=self._source._stale_after_hours,
            include_succeeded=self._source._include_succeeded,
        )
        self._source._tables = rows
        for row in rows["review_items"]:
            yield StreamRecord(data=row)


def _collect_operations_tables(
    *,
    session_factory: Callable[[], Session],
    connector: ConnectorConfig,
    lookback_days: int,
    stale_after_hours: int,
    include_succeeded: bool,
) -> dict[str, list[dict[str, Any]]]:
    now = _utc_now()
    since = now - timedelta(days=lookback_days)
    tables: dict[str, list[dict[str, Any]]] = {
        "connector_runs": [],
        "failed_pipeline_nodes": [],
        "stale_automations": [],
        "missing_outputs": [],
        "review_items": [],
    }
    with session_factory() as session:
        connectors = {
            item.id: item
            for item in session.exec(
                select(ConnectorConfig)
                .where(ConnectorConfig.project_id == connector.project_id)
                .where(ConnectorConfig.tenant_id == connector.tenant_id)
            ).all()
        }
        definitions = {
            item.id: item
            for item in session.exec(
                select(ManagedPipelineDefinition)
                .where(ManagedPipelineDefinition.project_id == connector.project_id)
                .where(ManagedPipelineDefinition.tenant_id == connector.tenant_id)
                .where(col(ManagedPipelineDefinition.archived_at).is_(None))
            ).all()
        }
        nodes = session.exec(
            select(ManagedPipelineNode)
            .where(ManagedPipelineNode.project_id == connector.project_id)
            .where(ManagedPipelineNode.tenant_id == connector.tenant_id)
        ).all()
        node_names = {(node.definition_id, node.node_key): node.display_name for node in nodes}
        trigger_counts: dict[Any, int] = {}
        for trigger in session.exec(
            select(ManagedPipelineTrigger)
            .where(ManagedPipelineTrigger.project_id == connector.project_id)
            .where(ManagedPipelineTrigger.tenant_id == connector.tenant_id)
            .where(col(ManagedPipelineTrigger.enabled).is_(True))
        ).all():
            trigger_counts[trigger.definition_id] = trigger_counts.get(trigger.definition_id, 0) + 1

        runs = session.exec(
            select(ManagedPipelineRun)
            .where(ManagedPipelineRun.project_id == connector.project_id)
            .where(ManagedPipelineRun.tenant_id == connector.tenant_id)
            .where(ManagedPipelineRun.created_at >= since)
            .order_by(col(ManagedPipelineRun.created_at).desc())
        ).all()
        runs_by_id = {run.id: run for run in runs}
        latest_run_by_definition: dict[Any, ManagedPipelineRun] = {}
        for run in runs:
            latest_run_by_definition.setdefault(run.definition_id, run)

        jobs = session.exec(
            select(IngestionJob)
            .where(IngestionJob.project_id == connector.project_id)
            .where(IngestionJob.tenant_id == connector.tenant_id)
            .where(IngestionJob.created_at >= since)
            .where(IngestionJob.job_type == CONNECTOR_SYNC_JOB_TYPE)
            .order_by(col(IngestionJob.created_at).desc())
        ).all()
        for job in jobs:
            if not include_succeeded and job.status in {"complete", "succeeded"}:
                continue
            source_connector = connectors.get(job.connector_id) if job.connector_id else None
            row = {
                "job_id": str(job.id),
                "connector_id": str(job.connector_id) if job.connector_id else None,
                "connector_name": source_connector.display_name if source_connector else None,
                "connector_type": source_connector.connector_type if source_connector else None,
                "status": job.status,
                "total_files": job.total_files,
                "processed_files": job.processed_files,
                "skipped_files": job.skipped_files,
                "failed_files": job.failed_files,
                "error_message": job.error_message,
                "started_at": _iso(job.started_at),
                "completed_at": _iso(job.completed_at),
                "updated_at": _iso(job.updated_at),
            }
            tables["connector_runs"].append(row)
            if job.status in {"failed", "cancelled"} or job.failed_files:
                _add_review_item(
                    tables,
                    severity="error" if job.status == "failed" else "warning",
                    issue_type="connector_run_needs_review",
                    subject=str(row["connector_name"] or row["connector_id"] or job.id),
                    detail=job.error_message or f"Connector sync status is {job.status}.",
                    source_table="connector_runs",
                    source_id=str(job.id),
                    observed_at=now,
                )

        run_nodes = session.exec(
            select(ManagedPipelineRunNode)
            .where(ManagedPipelineRunNode.project_id == connector.project_id)
            .where(ManagedPipelineRunNode.tenant_id == connector.tenant_id)
            .where(ManagedPipelineRunNode.created_at >= since)
            .order_by(col(ManagedPipelineRunNode.created_at).desc())
        ).all()
        for run_node in run_nodes:
            pipeline_run = runs_by_id.get(run_node.run_id)
            definition = definitions.get(run_node.definition_id)
            workflow_name = definition.name if definition else None
            node_name = node_names.get((run_node.definition_id, run_node.node_key))
            if run_node.status == "failed":
                sample = run_node.error_samples[0] if run_node.error_samples else {}
                detail = sample.get("message") if isinstance(sample, dict) else None
                row = {
                    "run_node_id": str(run_node.id),
                    "run_id": str(run_node.run_id),
                    "workflow_id": str(run_node.definition_id),
                    "workflow_name": workflow_name,
                    "node_key": run_node.node_key,
                    "node_name": node_name,
                    "node_type": run_node.node_type,
                    "status": run_node.status,
                    "attempt_count": run_node.attempt_count,
                    "error_detail": detail
                    or (pipeline_run.terminal_error_summary if pipeline_run else None),
                    "started_at": _iso(run_node.started_at),
                    "completed_at": _iso(run_node.completed_at),
                }
                tables["failed_pipeline_nodes"].append(row)
                _add_review_item(
                    tables,
                    severity="error",
                    issue_type="pipeline_node_failed",
                    subject=f"{workflow_name or run_node.definition_id}: {run_node.node_key}",
                    detail=str(row["error_detail"] or "Pipeline node failed."),
                    source_table="failed_pipeline_nodes",
                    source_id=str(run_node.id),
                    observed_at=now,
                )
            if (
                run_node.status == "succeeded"
                and run_node.node_type in _OUTPUT_NODE_TYPES
                and not run_node.output_assets
            ):
                row = {
                    "run_node_id": str(run_node.id),
                    "run_id": str(run_node.run_id),
                    "workflow_id": str(run_node.definition_id),
                    "workflow_name": workflow_name,
                    "node_key": run_node.node_key,
                    "node_name": node_name,
                    "node_type": run_node.node_type,
                    "status": run_node.status,
                    "completed_at": _iso(run_node.completed_at),
                    "detail": "Node succeeded but did not attach inspectable output assets.",
                }
                tables["missing_outputs"].append(row)
                _add_review_item(
                    tables,
                    severity="warning",
                    issue_type="missing_node_outputs",
                    subject=f"{workflow_name or run_node.definition_id}: {run_node.node_key}",
                    detail=str(row["detail"]),
                    source_table="missing_outputs",
                    source_id=str(run_node.id),
                    observed_at=now,
                )

        for definition in definitions.values():
            if not definition.triggers_enabled:
                continue
            latest = latest_run_by_definition.get(definition.id)
            last_activity_at = (
                latest.completed_at or latest.started_at or latest.created_at
                if latest
                else None
            )
            age_hours = _hours_since(last_activity_at, now=now)
            if age_hours is None or age_hours >= stale_after_hours:
                stale_row: dict[str, Any] = {
                    "definition_id": str(definition.id),
                    "workflow_name": definition.name,
                    "triggers_enabled": definition.triggers_enabled,
                    "active_trigger_count": trigger_counts.get(definition.id, 0),
                    "last_run_id": str(latest.id) if latest else None,
                    "last_run_status": latest.status if latest else None,
                    "last_activity_at": _iso(last_activity_at),
                    "hours_since_last_activity": age_hours,
                    "stale_after_hours": stale_after_hours,
                }
                tables["stale_automations"].append(stale_row)
                _add_review_item(
                    tables,
                    severity="warning",
                    issue_type="stale_automation",
                    subject=definition.name,
                    detail=(
                        "No recent run found."
                        if latest is None
                        else f"Last activity was {age_hours} hours ago."
                    ),
                    source_table="stale_automations",
                    source_id=str(definition.id),
                    observed_at=now,
                )

    return tables


def _add_review_item(
    tables: dict[str, list[dict[str, Any]]],
    *,
    severity: str,
    issue_type: str,
    subject: str,
    detail: str,
    source_table: str,
    source_id: str,
    observed_at: datetime,
) -> None:
    tables["review_items"].append(
        {
            "review_key": _stable_key(issue_type, source_table, source_id),
            "severity": severity,
            "issue_type": issue_type,
            "subject": subject,
            "detail": detail,
            "source_table": source_table,
            "source_id": source_id,
            "observed_at": observed_at.isoformat(),
        }
    )


__all__ = ["LodgeProjectOperationsSource"]
