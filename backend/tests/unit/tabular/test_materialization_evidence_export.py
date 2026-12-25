"""Security and attribution contracts for the materialization evidence bundle."""

from __future__ import annotations

from pathlib import Path


def test_evidence_export_is_immutable_scoped_and_never_exports_query_text() -> None:
    script = (
        Path(__file__).parents[4] / "scripts" / "exports" / "export-materialization-evidence.sh"
    ).read_text()

    assert "umask 077" in script
    assert "if [[ -e $evidence_dir ]]" in script
    assert "complete.json" in script
    assert "baseline|terminal|post_reclaim" in script
    assert "snapshot_phase:$snapshot_phase" in script
    assert "aggregate_database_stats.csv" in script
    assert "wal_cluster_aggregate" in script
    assert "aggregate_io_stats.csv" in script
    assert "pg_stat_io" in script
    assert "profile_progress.csv" in script
    assert "profile_consolidation_cursor" in script
    assert "profile_consolidation_progress" in script
    assert "profile_consolidation_result" in script
    assert "profile_correctness.csv" in script
    assert "expected_distinct_entities" in script
    assert "freshness_status='fresh'" in script
    assert "freshness_status='stale'" in script
    assert "source_fingerprint" in script
    assert "thread_cpu_seconds" in script
    assert "iteration_seconds" in script
    assert "iteration_db_seconds" in script
    assert "iteration_items" in script
    assert "prometheus_status" in script
    assert "azure_status" in script
    assert "prometheus_available" in script
    assert "azure_available" in script
    assert "complete:false" in script
    assert "complete:true" in script
    assert "materialization:' || selected.run_id::text || ':%'" in script
    assert "materialization_run_id=runs.id" in script
    assert "project_branch_id IS NOT DISTINCT FROM runs.project_branch_id" in script
    assert "query_sql_text" not in script
    assert "activity.query," not in script
    assert "activity.query\n" not in script
    assert "'query',query" not in script


def test_unrelated_query_sentinel_cannot_be_selected_as_evidence() -> None:
    script = (
        Path(__file__).parents[4] / "scripts" / "exports" / "export-materialization-evidence.sh"
    ).read_text()
    unrelated_secret = "sentinel-secret-from-unrelated-session"

    assert unrelated_secret not in script
    assert "FROM pg_stat_activity\nWHERE datname=current_database()\n  AND EXISTS" in script
    assert "'query_id',query_id" in script


def test_prometheus_queries_remain_run_scoped_without_page_or_entity_labels() -> None:
    script = (
        Path(__file__).parents[4] / "scripts" / "exports" / "export-materialization-evidence.sh"
    ).read_text()

    prometheus_queries = [
        line
        for line in script.splitlines()
        if 'query="' in line and "lodge_materialization" in line
    ]
    assert prometheus_queries
    assert all("{run=~" in line for line in prometheus_queries)
    assert all("page=" not in line for line in prometheus_queries)
    assert all("entity_id=" not in line for line in prometheus_queries)
    assert all("cursor=" not in line for line in prometheus_queries)


def test_run_attribution_uses_the_complete_uuid_not_a_colliding_prefix() -> None:
    script = (
        Path(__file__).parents[4] / "scripts" / "exports" / "export-materialization-evidence.sh"
    ).read_text()

    assert "left(selected.run_id::text" not in script
    assert "selected.run_id::text || ':%'" in script
    assert "azure_wait_sampling_cluster_aggregate.csv" in script
    assert "'cluster_aggregate' attribution_scope" in script
    worker = (Path(__file__).parents[3] / "workers" / "tabular_materialization.py").read_text()
    assert 'f"materialization:{run_id}:{stage}"[:63]' in worker
    assert "str(run_id)[:8]" not in worker
