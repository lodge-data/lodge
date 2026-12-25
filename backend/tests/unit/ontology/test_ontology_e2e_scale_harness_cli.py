from types import SimpleNamespace

import backend.modules.ontology.e2e_scale.rollback_maintenance as rollback_maintenance


def test_post_rollback_storage_maintenance_targets_health_findings(monkeypatch) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    session = SimpleNamespace()
    before = {
        "database_mib": 100.0,
        "health_findings": [
            {
                "table": "entities",
                "metric": "estimated_dead_row_ratio",
                "summary": "entities has dead rows",
            },
            {
                "table": "network_graph_projection_edges",
                "metric": "index_to_heap_ratio",
                "summary": "network edges index bloat",
            },
        ],
    }
    post_vacuum = {"database_mib": 90.0, "health_findings": []}
    after = {"database_mib": 90.0, "health_findings": []}
    payloads = iter([before, post_vacuum, after])

    monkeypatch.setattr(
        rollback_maintenance,
        "storage_footprint",
        lambda _session: next(payloads),
    )
    monkeypatch.setattr(
        rollback_maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("vacuum", table_names)),
    )
    monkeypatch.setattr(
        rollback_maintenance,
        "reindex_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("reindex", table_names)),
    )

    payload = rollback_maintenance.run_post_rollback_storage_maintenance(
        session  # type: ignore[arg-type]
    )

    assert calls == [
        ("vacuum", ("entities",)),
        ("reindex", ("network_graph_projection_edges",)),
    ]
    assert payload == {
        "vacuum_tables": ["entities"],
        "reindex_tables": ["network_graph_projection_edges"],
        "second_pass_reindex_tables": [],
        "before_health_findings": before["health_findings"],
        "post_vacuum_health_findings": [],
        "after_health_findings": [],
        "before_database_mib": 100.0,
        "after_database_mib": 90.0,
    }


def test_post_rollback_storage_maintenance_reindexes_after_vacuum_findings(
    monkeypatch,
) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    session = SimpleNamespace()
    before = {
        "database_mib": 100.0,
        "health_findings": [
            {
                "table": "entity_relationships",
                "metric": "estimated_dead_row_ratio",
                "summary": "entity_relationships has dead rows",
            },
        ],
    }
    post_vacuum = {
        "database_mib": 96.0,
        "health_findings": [
            {
                "table": "entity_relationships",
                "metric": "index_to_heap_ratio",
                "summary": "entity_relationships has index bloat",
            },
        ],
    }
    after = {"database_mib": 92.0, "health_findings": []}
    payloads = iter([before, post_vacuum, after])

    monkeypatch.setattr(
        rollback_maintenance,
        "storage_footprint",
        lambda _session: next(payloads),
    )
    monkeypatch.setattr(
        rollback_maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("vacuum", table_names)),
    )
    monkeypatch.setattr(
        rollback_maintenance,
        "reindex_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("reindex", table_names)),
    )

    payload = rollback_maintenance.run_post_rollback_storage_maintenance(
        session  # type: ignore[arg-type]
    )

    assert calls == [
        ("vacuum", ("entity_relationships",)),
        ("reindex", ("entity_relationships",)),
    ]
    assert payload["reindex_tables"] == ["entity_relationships"]
    assert payload["second_pass_reindex_tables"] == ["entity_relationships"]
    assert payload["post_vacuum_health_findings"] == post_vacuum["health_findings"]
    assert payload["after_health_findings"] == []
