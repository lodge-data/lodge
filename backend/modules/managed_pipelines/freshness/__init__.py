"""Read-side freshness evaluator for managed pipelines.

Computes a per-node and rolled-up pipeline freshness signal by joining
the existing source-of-truth tables for each node type:

* ``connector_sync`` -> ``ConnectorConfig.last_sync_at``
* ``datatable_materialization`` -> ``AssetMaterialization.emitted_at``
  (asset_kind="datatable", asset_id=datatable_id)
* ``transform_run`` -> latest succeeded
  ``ManagedPipelineRunNode.completed_at`` for the node_key (these
  node types have no a-priori-known output asset, so the run record
  is the canonical "last data at" signal)

Pure function. No new tables, no caching for now -- a typical pipeline
has well under a dozen nodes and the joins are bounded by indexed
lookups, so the cost is negligible. If profiling shows otherwise, the
result is cheap to memoize per ``(definition_id, max(source_updated_at))``
without changing call sites.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.assets.materializations import AssetMaterialization
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNodeType,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.managed_pipelines.freshness.sweeps import (
    _ontology_projection_status,
    downstream_sweep_status,
)
from backend.modules.managed_pipelines.freshness.types import (
    DownstreamSweepStatus,
    FreshnessStatus,
    NodeFreshness,
    PipelineFreshnessSnapshot,
)
from backend.modules.managed_pipelines.service import (
    ManagedPipelineValidationError,
    definition_to_parts,
)

# Sensible defaults for pipelines whose freshness_policy is empty: warn
# at one hour, fail at one day. Operators set tighter values per pipeline
# via the freshness_policy JSONB on the definition.
_DEFAULT_WARN_MINUTES = 60
_DEFAULT_FAIL_MINUTES = 1440


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _coerce_uuid(value: Any) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _normalise_tz(value: Optional[datetime]) -> Optional[datetime]:
    if value is None or value.tzinfo is not None:
        return value
    # The test conftest builds schema from SQLModel.metadata which gives
    # naive columns; production migrations use TIMESTAMP WITH TIME ZONE.
    # Treat naive timestamps as UTC so age math works in both places.
    return value.replace(tzinfo=timezone.utc)


def _resolve_last_data_at(
    session: Session,
    *,
    node_type: str,
    node_config: dict[str, Any],
    node_key: str,
    last_run_node_completed: dict[str, datetime],
) -> Optional[datetime]:
    if node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        connector_id_raw = node_config.get("connector_id")
        if connector_id_raw is None:
            return None
        connector = visible_scoped_row_or_none(
            session, ConnectorConfig, _coerce_uuid(connector_id_raw)
        )
        return connector.last_sync_at if connector is not None else None

    if node_type == ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value:
        raw = node_config.get("datatable_id")
        if raw is None:
            return None
        asset_id = _coerce_uuid(raw)
        return session.exec(
            select(AssetMaterialization.emitted_at)
            .where(AssetMaterialization.asset_kind == "datatable")
            .where(AssetMaterialization.asset_id == asset_id)
            .order_by(col(AssetMaterialization.emitted_at).desc())
            .limit(1)
        ).first()

    # transform_run falls back to the run_node completion timestamp:
    # the output is determined dynamically by the executor.
    if node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        return last_run_node_completed.get(node_key)

    return None


def _classify_node(
    last_at: Optional[datetime],
    *,
    now: datetime,
    warn_minutes: int,
    fail_minutes: int,
) -> tuple[FreshnessStatus, Optional[float]]:
    if last_at is None:
        return FreshnessStatus.UNKNOWN, None
    age_seconds = max((now - last_at).total_seconds(), 0.0)
    age_minutes = age_seconds / 60
    if age_minutes >= fail_minutes:
        return FreshnessStatus.FAILED, age_seconds
    if age_minutes >= warn_minutes:
        return FreshnessStatus.STALE, age_seconds
    return FreshnessStatus.FRESH, age_seconds


def _rollup(node_results: list[NodeFreshness], *, latest_run_failed: bool) -> FreshnessStatus:
    """Pipeline-level rollup over per-node results.

    Priority: a recently-failed pipeline run beats per-node freshness;
    after that, FAILED > STALE > UNKNOWN-only > mixed UNKNOWN/FRESH ->
    STALE (degraded, partial signal) > FRESH.
    """
    if latest_run_failed:
        return FreshnessStatus.FAILED
    if not node_results:
        return FreshnessStatus.UNKNOWN
    statuses = {n.status for n in node_results}
    if FreshnessStatus.FAILED in statuses:
        return FreshnessStatus.FAILED
    if FreshnessStatus.STALE in statuses:
        return FreshnessStatus.STALE
    if statuses == {FreshnessStatus.UNKNOWN}:
        return FreshnessStatus.UNKNOWN
    if FreshnessStatus.UNKNOWN in statuses:
        # Some nodes have data, some don't -- treat the missing-signal
        # ones as a soft degradation rather than masking it as FRESH.
        return FreshnessStatus.STALE
    return FreshnessStatus.FRESH


_LATEST_RUN_FAILED_NO_SUMMARY = "Run failed without a recorded error summary."


def _latest_run_summary(session: Session, definition_id: uuid.UUID) -> tuple[bool, Optional[str]]:
    """Return (latest_run_failed, error_summary) for the most recent run.

    Single query so the dashboard can both rollup-classify and
    explain *why* a pipeline is FAILED even when per-node freshness
    looks OK (the failed run's connector subsequently succeeded, etc.).

    Contract: ``error_summary`` is non-None iff the latest run failed.
    A successful or in-progress latest run returns None. A failed run
    with a NULL ``terminal_error_summary`` returns a generic fallback
    string so the dashboard always has something to render -- avoids
    the silent-empty-callout case where the pipeline is FAILED but
    the user sees no explanation.
    """
    statement = (
        select(ManagedPipelineRun.status, ManagedPipelineRun.terminal_error_summary)
        .where(ManagedPipelineRun.definition_id == definition_id)
        .order_by(col(ManagedPipelineRun.created_at).desc())
        .limit(1)
    )
    row = session.exec(statement).first()
    if row is None:
        return False, None
    status, summary = row
    failed = status == ManagedPipelineRunStatus.FAILED.value
    if not failed:
        return False, None
    return True, summary or _LATEST_RUN_FAILED_NO_SUMMARY


# Bound the run-node scan so a long-lived pipeline (hourly for a year
# = ~8k run_nodes) doesn't pay full-table-scan cost on every dashboard
# poll. Connector/transform outputs stabilise within the first handful
# of runs; 200 is a generous ceiling.
_OUTPUT_ASSET_LOOKBACK_LIMIT = 200


def _pipeline_output_datatable_ids(session: Session, definition_id: uuid.UUID) -> set[uuid.UUID]:
    rows = session.scalars(
        select(ManagedPipelineRunNode.output_assets)
        .where(ManagedPipelineRunNode.definition_id == definition_id)
        .order_by(col(ManagedPipelineRunNode.completed_at).desc().nullslast())
        .limit(_OUTPUT_ASSET_LOOKBACK_LIMIT)
    ).all()
    out: set[uuid.UUID] = set()
    for assets in rows:
        if not isinstance(assets, list):
            continue
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            if asset.get("asset_kind") != "datatable":
                continue
            raw = asset.get("asset_id")
            try:
                out.add(uuid.UUID(str(raw)))
            except (TypeError, ValueError):
                continue
    return out


def _ontology_rollup(
    session: Session,
    *,
    definition_id: uuid.UUID,
    project_id: uuid.UUID,
    now: datetime,
    warn_minutes: int,
    fail_minutes: int,
) -> tuple[Optional[FreshnessStatus], int]:
    """Worst-of freshness across active TabularOntologyMappings on this
    pipeline's outputs, plus the count of bound mappings.

    Returns (None, 0) when no mappings are bound -- the dashboard
    surfaces that as a "configure ontology" CTA. Returns (UNKNOWN, n)
    when mappings exist but none have ever materialized successfully.
    """
    output_ids = _pipeline_output_datatable_ids(session, definition_id)
    if not output_ids:
        return None, 0
    # Defense in depth: scope by project_id even though datatable_ids
    # already came from this project's pipeline outputs.
    mappings = session.scalars(
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.project_id == project_id)
        .where(col(TabularOntologyMapping.datatable_id).in_(list(output_ids)))
        .where(TabularOntologyMapping.status == "active")
    ).all()
    if not mappings:
        return None, 0
    mapping_ids = [m.id for m in mappings]
    runs = session.scalars(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id).in_(mapping_ids))
        .where(TabularOntologyMaterializationRun.status == "completed")
        .order_by(col(TabularOntologyMaterializationRun.completed_at).desc())
    ).all()
    latest_completed_by_mapping: dict[uuid.UUID, datetime] = {}
    for run in runs:
        if run.completed_at is None:
            continue
        latest_completed_by_mapping.setdefault(run.mapping_id, run.completed_at)
    statuses: set[FreshnessStatus] = set()
    for mapping in mappings:
        last_at = _normalise_tz(latest_completed_by_mapping.get(mapping.id))
        status, _age = _classify_node(
            last_at, now=now, warn_minutes=warn_minutes, fail_minutes=fail_minutes
        )
        statuses.add(status)
    if FreshnessStatus.FAILED in statuses:
        rollup = FreshnessStatus.FAILED
    elif FreshnessStatus.STALE in statuses:
        rollup = FreshnessStatus.STALE
    elif statuses == {FreshnessStatus.UNKNOWN}:
        rollup = FreshnessStatus.UNKNOWN
    elif FreshnessStatus.UNKNOWN in statuses:
        rollup = FreshnessStatus.STALE
    else:
        rollup = FreshnessStatus.FRESH
    return rollup, len(mappings)


def _last_succeeded_run_node_completed_by_key(
    session: Session, definition_id: uuid.UUID
) -> dict[str, datetime]:
    statement = (
        select(ManagedPipelineRunNode.node_key, ManagedPipelineRunNode.completed_at)
        .where(ManagedPipelineRunNode.definition_id == definition_id)
        .where(ManagedPipelineRunNode.status == ManagedPipelineRunStatus.SUCCEEDED.value)
        .where(col(ManagedPipelineRunNode.completed_at).is_not(None))
        .order_by(col(ManagedPipelineRunNode.completed_at).desc())
    )
    latest: dict[str, datetime] = {}
    for node_key, completed_at in session.exec(statement).all():
        if node_key in latest or completed_at is None:
            continue
        latest[node_key] = completed_at
    return latest


def evaluate_pipeline_freshness(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    now: Optional[datetime] = None,
) -> PipelineFreshnessSnapshot:
    """Compute the per-node freshness of a managed pipeline.

    Compares each node's "last data at" timestamp against the
    definition's ``freshness_policy`` and rolls up to a pipeline-level
    status. Returns a frozen snapshot suitable for direct API
    serialization.
    """
    now = now or _utcnow()
    policy = definition.freshness_policy or {}
    warn_minutes = int(policy.get("warn_after_minutes") or _DEFAULT_WARN_MINUTES)
    fail_minutes = int(policy.get("fail_after_minutes") or _DEFAULT_FAIL_MINUTES)
    if warn_minutes <= 0 or fail_minutes <= 0:
        raise ManagedPipelineValidationError(
            "freshness_policy.warn_after_minutes and fail_after_minutes must be positive"
        )
    if fail_minutes < warn_minutes:
        raise ManagedPipelineValidationError(
            "freshness_policy.fail_after_minutes must be >= warn_after_minutes"
        )

    last_run_node_completed = _last_succeeded_run_node_completed_by_key(session, definition.id)
    nodes, _triggers = definition_to_parts(session, definition)

    node_results: list[NodeFreshness] = []
    for node in nodes:
        last_at = _normalise_tz(
            _resolve_last_data_at(
                session,
                node_type=node.node_type,
                node_config=node.config or {},
                node_key=node.node_key,
                last_run_node_completed=last_run_node_completed,
            )
        )
        status, age_seconds = _classify_node(
            last_at, now=now, warn_minutes=warn_minutes, fail_minutes=fail_minutes
        )
        node_results.append(
            NodeFreshness(
                node_key=node.node_key,
                node_type=node.node_type,
                last_data_at=last_at,
                age_seconds=age_seconds,
                status=status,
            )
        )

    latest_run_failed, latest_run_error = _latest_run_summary(session, definition.id)
    rollup = _rollup(node_results, latest_run_failed=latest_run_failed)
    ontology_rollup, ontology_mapping_count = _ontology_rollup(
        session,
        definition_id=definition.id,
        project_id=definition.project_id,
        now=now,
        warn_minutes=warn_minutes,
        fail_minutes=fail_minutes,
    )
    return PipelineFreshnessSnapshot(
        definition_id=definition.id,
        name=definition.name,
        status=rollup,
        nodes=tuple(node_results),
        warn_after_minutes=warn_minutes,
        fail_after_minutes=fail_minutes,
        latest_run_error=latest_run_error,
        ontology_rollup=ontology_rollup,
        ontology_mapping_count=ontology_mapping_count,
    )


__all__ = [
    "DownstreamSweepStatus",
    "FreshnessStatus",
    "NodeFreshness",
    "PipelineFreshnessSnapshot",
    "_ontology_projection_status",
    "downstream_sweep_status",
    "evaluate_pipeline_freshness",
]
