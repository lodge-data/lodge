"""Prometheus projection of durable network-graph closeout work."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql

logger = logging.getLogger(__name__)

_TERMINAL_EXECUTION_LIMIT = 100
_ROW_BATCH_SIZE = 64
_QUERY = text(
    f"""
    WITH recent_terminal AS (
        SELECT id
        FROM asset_graph_executions
        WHERE asset_key = 'network_graph_projection'
          AND status IN ('succeeded', 'dead_letter', 'cancelled')
          AND last_finished_at >= now() - interval '24 hours'
        ORDER BY last_finished_at DESC, id DESC
        LIMIT :terminal_execution_limit
    )
    SELECT execution.id::text AS execution,
           coalesce(execution.partition_key, '') AS project,
           coalesce(execution.project_branch_id::text, '') AS branch,
           execution.status,
           execution.attempts,
           execution.max_attempts,
           CASE WHEN execution.last_error IS NULL THEN 0 ELSE 1 END AS error_count,
           extract(epoch FROM execution.created_at) AS created_at,
           extract(epoch FROM execution.next_attempt_at) AS next_attempt_at,
           extract(epoch FROM execution.last_trigger_event_at) AS trigger_at,
           extract(epoch FROM execution.last_started_at) AS started_at,
           extract(epoch FROM execution.last_finished_at) AS finished_at,
           extract(epoch FROM execution.dead_lettered_at) AS dead_lettered_at,
           execution.stage AS current_stage,
           execution.rows_processed,
           execution.rows_total,
           extract(epoch FROM execution.active_stage_started_at) AS active_stage_started_at,
           extract(epoch FROM execution.active_stage_heartbeat_at) AS active_stage_heartbeat_at,
           execution.telemetry,
           projection.node_count,
           projection.edge_count,
           closeout.metadata_json->'projection_stage_timings_sec' AS stage_seconds,
           closeout.metadata_json->>'layout_sec' AS layout_seconds,
           closeout.metadata_json->>'layout_nodes' AS layout_nodes
    FROM asset_graph_executions execution
    LEFT JOIN network_graph_projections projection
      ON projection.project_id::text = execution.partition_key
     AND {
        same_scope_sql(
            "projection.project_branch_id",
            "execution.project_branch_id",
            left_table="network_graph_projections",
            right_table="asset_graph_executions",
        )
    }
     AND projection.tenant_id IS NOT DISTINCT FROM execution.tenant_id
    LEFT JOIN LATERAL (
        SELECT materialization.metadata_json
        FROM asset_materializations materialization
        WHERE materialization.asset_kind = 'network_graph_projection'
          AND materialization.asset_id = projection.id
          AND materialization.emitted_at >= execution.last_started_at
          AND materialization.emitted_at <= execution.last_finished_at
        ORDER BY materialization.emitted_at DESC, materialization.id DESC
        LIMIT 1
    ) closeout ON execution.status = 'succeeded'
    WHERE execution.asset_key = 'network_graph_projection'
      AND (execution.status IN ('queued', 'running')
           OR execution.id IN (SELECT id FROM recent_terminal))
    """
)

_LABELS = ["execution", "project", "branch", "status"]
_TIMESTAMP_COLUMNS = (
    ("created", "created_at"),
    ("next_attempt", "next_attempt_at"),
    ("trigger", "trigger_at"),
    ("started", "started_at"),
    ("finished", "finished_at"),
    ("dead_lettered", "dead_lettered_at"),
)
_ALLOWED_STAGES = frozenset(
    {
        "change_aware_skip",
        "prepare_membership_stage",
        "stage_foreign_memberships",
        "stage_foreign_entities",
        "prepare_entity_stage",
        "prepare_relationship_stage",
        "prepare_relationship_inputs",
        "classify_changed_relationships",
        "prepare_affected_entities",
        "prepare_degree_stage",
        "delete_disappeared_nodes",
        "insert_nodes",
        "prepare_node_stage",
        "delete_disappeared_edges",
        "insert_edges",
        "maintain_projection_tables",
        "count_nodes",
        "count_edges",
        "count_communities",
        "count_relationship_pairs",
        "layout",
        "graph_signature",
        "projection_rows",
        # Every stage the multilevel layout can sit in, in the order one
        # generation walks them. An unknown stage is dropped silently, so a
        # projection parked for minutes in a refinement level would publish an
        # empty active-stage gauge -- exactly the "is it stuck?" signal the
        # gauge exists to give.
        "layout_signature",
        "layout_prepare_node_index",
        "layout_affected_probe",
        "layout_components",
        "layout_force_small_components",
        "layout_force_coarsest",
        "layout_force_refine",
        "layout_edge_read",
        "layout_coordinate_write",
        "binary_node_prepare",
        "binary_node_index",
        "binary_node_statistics",
        "binary_edge_prepare",
        "binary_edge_index",
        "binary_edge_statistics",
        "binary_edge_bounds",
        "binary_edge_bounds_index",
        "binary_edge_bounds_statistics",
        "binary_stage_cleanup",
        "binary_community_count",
        "binary_node_read",
        "binary_edge_read",
        "binary_pack_write",
        "binary_window_prewarm",
        "materialization_event",
        "closeout_commit",
        "projection_table_maintenance",
        "projection_orphan_prune",
        "closeout_metadata_commit",
        "closeout_complete",
    }
)
_ALLOWED_SQL = frozenset(
    {
        "binary_node_prepare",
        "binary_node_index",
        "binary_node_statistics",
        "binary_edge_prepare",
        "binary_edge_index",
        "binary_edge_statistics",
        "binary_edge_bounds",
        "binary_edge_bounds_index",
        "binary_edge_bounds_statistics",
        "binary_stage_cleanup",
        "binary_community_count",
        "binary_node_read",
        "binary_edge_read",
        "asset_materializations_insert",
        "graph_signature",
        "network_graph_projection_closeout",
        "network_graph_projection_edges",
        "network_graph_projection_nodes",
        "network_graph_projection_orphan_prune",
        "network_graph_projection_tables_analyze",
        "network_graph_projection_window",
        "network_graph_projections_commit",
        "network_graph_projections_metadata_commit",
        "object_storage_payload",
        "projection_rows",
        "prepare_membership_stage",
        "stage_foreign_memberships",
        "stage_foreign_entities",
        "prepare_entity_stage",
        "prepare_relationship_stage",
        "prepare_relationship_inputs",
        "classify_changed_relationships",
        "prepare_affected_entities",
        "prepare_degree_stage",
        "delete_disappeared_nodes",
        "insert_nodes",
        "prepare_node_stage",
        "delete_disappeared_edges",
        "insert_edges",
        "maintain_projection_tables",
        "count_nodes",
        "count_edges",
        "count_communities",
        "count_relationship_pairs",
        "layout_signature",
        "layout_prepare_node_index",
        "layout_affected_probe",
        "layout_components",
        "layout_force_small_components",
        "layout_force_coarsest",
        "layout_force_refine",
        "layout_edge_read",
        "layout_coordinate_write",
    }
)


class NetworkProjectionCollector(Collector):
    """Export active and recent durable graph projection executions."""

    def collect(self) -> Iterator[GaugeMetricFamily]:
        status_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_status",
            "One for the graph projection execution's current lifecycle status.",
            labels=_LABELS,
        )
        lifecycle_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_lifecycle_count",
            "Graph projection attempt limits, attempts, and terminal errors.",
            labels=[*_LABELS, "kind"],
        )
        timestamp_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_timestamp_seconds",
            "Graph projection execution lifecycle timestamps as Unix seconds.",
            labels=[*_LABELS, "kind"],
        )
        output_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_items",
            "Latest committed graph projection output sizes.",
            labels=[*_LABELS, "kind"],
        )
        stage_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_stage_seconds",
            "Latest committed graph projection wall-clock seconds by fixed stage.",
            labels=[*_LABELS, "stage"],
        )
        active_stage_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_active_stage_seconds",
            "Current graph projection stage elapsed seconds, including active runs.",
            labels=[*_LABELS, "stage"],
        )
        active_items_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_active_stage_items",
            "Current graph projection stage items completed.",
            labels=[*_LABELS, "stage"],
        )
        active_bytes_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_active_stage_bytes",
            "Current graph projection stage bytes spooled or written.",
            labels=[*_LABELS, "stage"],
        )
        active_db_seconds_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_active_stage_db_wait_seconds",
            "Current graph projection driver execute/fetch wait seconds.",
            labels=[*_LABELS, "stage"],
        )
        active_rss_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_active_stage_rss_bytes",
            "Current graph projection process RSS high-water bytes.",
            labels=[*_LABELS, "stage"],
        )
        active_sql_gauge = GaugeMetricFamily(
            "lodge_materialization_graph_projection_active_stage_sql_info",
            "Current bounded graph projection SQL phase attribution.",
            labels=[*_LABELS, "stage", "sql"],
        )
        terminal_stage_gauges = {
            suffix: GaugeMetricFamily(
                f"lodge_materialization_graph_projection_terminal_stage_{suffix}",
                f"Recent terminal graph projection stage {suffix}.",
                labels=[*_LABELS, "stage"],
            )
            for suffix in ("seconds", "items", "bytes", "db_wait_seconds", "rss_bytes")
        }
        gauges = (
            status_gauge,
            lifecycle_gauge,
            timestamp_gauge,
            output_gauge,
            stage_gauge,
            active_stage_gauge,
            active_items_gauge,
            active_bytes_gauge,
            active_db_seconds_gauge,
            active_rss_gauge,
            active_sql_gauge,
            *terminal_stage_gauges.values(),
        )
        try:
            from backend.app_database import engine

            with engine.connect() as connection:
                result = connection.execution_options(
                    stream_results=True, max_row_buffer=_ROW_BATCH_SIZE
                ).execute(
                    _QUERY,
                    {"terminal_execution_limit": _TERMINAL_EXECUTION_LIMIT},
                )
                for row in result.mappings().yield_per(_ROW_BATCH_SIZE):
                    _add_row_metrics(
                        row,
                        status_gauge=status_gauge,
                        lifecycle_gauge=lifecycle_gauge,
                        timestamp_gauge=timestamp_gauge,
                        output_gauge=output_gauge,
                        stage_gauge=stage_gauge,
                        active_stage_gauge=active_stage_gauge,
                        active_items_gauge=active_items_gauge,
                        active_bytes_gauge=active_bytes_gauge,
                        active_db_seconds_gauge=active_db_seconds_gauge,
                        active_rss_gauge=active_rss_gauge,
                        active_sql_gauge=active_sql_gauge,
                        terminal_stage_gauges=terminal_stage_gauges,
                    )
        except Exception:  # noqa: BLE001 - a scrape must remain available
            logger.debug("network projection telemetry query failed", exc_info=True)
            for gauge in gauges:
                gauge.samples.clear()
        yield from gauges


def _add_row_metrics(
    row: Mapping[Any, Any],
    *,
    status_gauge: GaugeMetricFamily,
    lifecycle_gauge: GaugeMetricFamily,
    timestamp_gauge: GaugeMetricFamily,
    output_gauge: GaugeMetricFamily,
    stage_gauge: GaugeMetricFamily,
    active_stage_gauge: GaugeMetricFamily,
    active_items_gauge: GaugeMetricFamily,
    active_bytes_gauge: GaugeMetricFamily,
    active_db_seconds_gauge: GaugeMetricFamily,
    active_rss_gauge: GaugeMetricFamily,
    active_sql_gauge: GaugeMetricFamily,
    terminal_stage_gauges: Mapping[str, GaugeMetricFamily] | None = None,
) -> None:
    labels = [str(row[name] or "") for name in _LABELS]
    status_gauge.add_metric(labels, 1)
    for kind, column in (
        ("attempts", "attempts"),
        ("max_attempts", "max_attempts"),
        ("terminal_errors", "error_count"),
    ):
        lifecycle_gauge.add_metric([*labels, kind], _as_float(row[column]))
    for kind, column in _TIMESTAMP_COLUMNS:
        value = row[column]
        if value is not None:
            timestamp_gauge.add_metric([*labels, kind], _as_float(value))
    # Projection metadata describes the last committed output. Publishing it
    # against a newer queued/running/failed execution would make stale work
    # look like the current closeout result.
    if row["status"] == "succeeded":
        for kind, column in (("nodes", "node_count"), ("edges", "edge_count")):
            output_gauge.add_metric([*labels, kind], _as_float(row[column]))
        _add_stage_values(stage_gauge, labels, row["stage_seconds"])
        if row["layout_seconds"] is not None:
            stage_gauge.add_metric([*labels, "layout"], _as_float(row["layout_seconds"]))
        if row["layout_nodes"] is not None:
            output_gauge.add_metric([*labels, "layout_nodes"], _as_float(row["layout_nodes"]))
        if terminal_stage_gauges is not None:
            _add_terminal_telemetry(terminal_stage_gauges, labels, row["telemetry"])
    if row["status"] in {"queued", "running"}:
        stage = str(row["current_stage"] or "")
        if stage in _ALLOWED_STAGES:
            active_labels = [*labels, stage]
            telemetry = _as_mapping(row["telemetry"])
            stages = _as_mapping(telemetry.get("stages"))
            stage_values = _as_mapping(stages.get(stage))
            started = row["active_stage_started_at"]
            now_epoch = datetime.now(timezone.utc).timestamp()
            elapsed = 0.0
            heartbeat = row.get("active_stage_heartbeat_at")
            heartbeat_age = (
                max(0.0, now_epoch - _as_float(heartbeat)) if heartbeat is not None else 0.0
            )
            if started is not None and heartbeat_age <= 15.0:
                elapsed = max(0.0, now_epoch - _as_float(started))
            active_stage_gauge.add_metric(
                active_labels,
                max(elapsed, _as_float(stage_values.get("seconds"))),
            )
            active_items_gauge.add_metric(active_labels, _as_float(row["rows_processed"]))
            active_bytes_gauge.add_metric(active_labels, _as_float(stage_values.get("bytes")))
            active_db_seconds_gauge.add_metric(
                active_labels,
                _as_float(stage_values.get("db_wait_seconds")),
            )
            active_rss_gauge.add_metric(
                active_labels,
                _as_float(
                    stage_values.get("rss_peak_bytes") or telemetry.get("rss_high_water_bytes")
                ),
            )
            lifecycle_gauge.add_metric([*labels, "active_heartbeat_age_seconds"], heartbeat_age)
            lifecycle_gauge.add_metric(
                [*labels, "active_stage_stale"], 1.0 if heartbeat_age > 15.0 else 0.0
            )
            seen_sql: set[tuple[str, str]] = set()
            current_sql = str(telemetry.get("current_sql") or "")
            if current_sql in _ALLOWED_SQL:
                active_sql_gauge.add_metric([*active_labels, current_sql], 1)
                seen_sql.add((stage, current_sql))
            for statement in telemetry.get("statements", []):
                statement_map = _as_mapping(statement)
                sql = str(statement_map.get("sql") or "")
                statement_stage = str(statement_map.get("stage") or stage)
                if (
                    sql in _ALLOWED_SQL
                    and statement_stage in _ALLOWED_STAGES
                    and (statement_stage, sql) not in seen_sql
                ):
                    active_sql_gauge.add_metric(
                        [*labels, statement_stage, sql],
                        1,
                    )
                    seen_sql.add((statement_stage, sql))


def _add_stage_values(gauge: GaugeMetricFamily, labels: list[str], values: object) -> None:
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            return
    if not isinstance(values, dict):
        return
    for stage, value in values.items():
        if stage not in _ALLOWED_STAGES:
            continue
        try:
            gauge.add_metric([*labels, stage], float(value))
        except (TypeError, ValueError):
            continue


def _add_terminal_telemetry(
    gauges: Mapping[str, GaugeMetricFamily],
    labels: list[str],
    telemetry: object,
) -> None:
    telemetry_map = _as_mapping(telemetry)
    stages = _as_mapping(telemetry_map.get("stages"))
    for stage, values in stages.items():
        if stage not in _ALLOWED_STAGES:
            continue
        stage_values = _as_mapping(values)
        for suffix in gauges:
            value = stage_values.get(suffix)
            if value is None and suffix == "rss_bytes":
                value = stage_values.get("rss_peak_bytes")
            if value is not None:
                gauges[suffix].add_metric([*labels, stage], _as_float(value))


def _as_mapping(value: object) -> Mapping[Any, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, Mapping) else {}


def _as_float(value: object) -> float:
    if not isinstance(value, (int, float, str, Decimal)):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


__all__ = ["NetworkProjectionCollector"]
