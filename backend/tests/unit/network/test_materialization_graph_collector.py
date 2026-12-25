from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.core.observability.network_projection_collector import NetworkProjectionCollector


def test_network_projection_collector_exports_closeout_without_dynamic_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = MagicMock()
    connection.execution_options.return_value = connection
    result = MagicMock()
    result.mappings.return_value.yield_per.return_value = iter(
        [
            {
                "execution": "execution-id",
                "project": "project-id",
                "branch": "",
                "status": "succeeded",
                "attempts": 2,
                "max_attempts": 3,
                "error_count": 0,
                "created_at": 1.0,
                "next_attempt_at": 2.0,
                "trigger_at": 2.5,
                "started_at": 3.0,
                "finished_at": 8.0,
                "dead_lettered_at": None,
                "node_count": 10,
                "edge_count": 20,
                "stage_seconds": {
                    "insert_nodes": 1.5,
                    "customer_supplied_stage": 99,
                },
                "layout_seconds": "2.5",
                "layout_nodes": "10",
                "telemetry": {},
            }
        ]
    )
    connection.execute.return_value = result
    context = MagicMock()
    context.__enter__.return_value = connection
    monkeypatch.setattr("backend.app_database.engine", SimpleNamespace(connect=lambda: context))

    families = {family.name: family for family in NetworkProjectionCollector().collect()}

    assert families["lodge_materialization_graph_projection_status"].samples[0].value == 1
    lifecycle = families["lodge_materialization_graph_projection_lifecycle_count"].samples
    assert {sample.labels["kind"]: sample.value for sample in lifecycle} == {
        "attempts": 2.0,
        "max_attempts": 3.0,
        "terminal_errors": 0.0,
    }
    stages = families["lodge_materialization_graph_projection_stage_seconds"].samples
    assert {sample.labels["stage"]: sample.value for sample in stages} == {
        "insert_nodes": 1.5,
        "layout": 2.5,
    }
    outputs = families["lodge_materialization_graph_projection_items"].samples
    assert {sample.labels["kind"]: sample.value for sample in outputs} == {
        "nodes": 10.0,
        "edges": 20.0,
        "layout_nodes": 10.0,
    }
    allowed_labels = {"execution", "project", "branch", "status", "kind", "stage"}
    assert all(
        set(sample.labels) <= allowed_labels
        for family in families.values()
        for sample in family.samples
    )
    query = str(connection.execute.call_args.args[0])
    assert "LIMIT :terminal_execution_limit" in query
    assert connection.execute.call_args.args[1]["terminal_execution_limit"] == 100
    assert "interval '24 hours'" in query
    assert "materialization.emitted_at >= execution.last_started_at" in query
    assert "materialization.emitted_at <= execution.last_finished_at" in query


@pytest.mark.parametrize('stage', [
    'binary_node_prepare', 'binary_node_index', 'binary_node_statistics',
    'binary_edge_prepare', 'binary_edge_index', 'binary_edge_statistics',
    'binary_edge_bounds', 'binary_edge_bounds_index', 'binary_edge_bounds_statistics',
    'binary_stage_cleanup', 'binary_community_count', 'binary_node_read', 'binary_edge_read',
])
def test_indexed_binary_phases_remain_visible_in_metrics(monkeypatch, stage):
    connection = MagicMock()
    connection.execution_options.return_value = connection
    result = MagicMock()
    result.mappings.return_value.yield_per.return_value = iter([{
        'execution': 'execution', 'project': 'project', 'branch': '', 'status': 'running',
        'attempts': 1, 'max_attempts': 3, 'error_count': 0,
        'created_at': None, 'next_attempt_at': None, 'trigger_at': None,
        'started_at': None, 'finished_at': None, 'dead_lettered_at': None,
        'current_stage': stage, 'rows_processed': 10, 'rows_total': 20,
        'active_stage_started_at': 1.0, 'active_stage_heartbeat_at': 2.0,
        'telemetry': {'current_sql': stage, 'stages': {stage: {'seconds': 3.0}},
                      'statements': [{'stage': stage, 'sql': stage,
                                      'execute_db_wait_seconds': 2.0,
                                      'fetch_db_wait_seconds': 1.0}]},
    }])
    connection.execute.return_value = result
    context = MagicMock()
    context.__enter__.return_value = connection
    monkeypatch.setattr('backend.app_database.engine', SimpleNamespace(connect=lambda: context))
    families = list(NetworkProjectionCollector().collect())
    samples = [sample for family in families for sample in family.samples]
    assert any(sample.labels.get('stage') == stage and sample.value == 3.0 for sample in samples)
    assert any(sample.labels.get('sql') == stage for sample in samples)
