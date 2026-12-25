from types import SimpleNamespace

import backend.scripts.ontology.ontology_storage_maintenance as maintenance


def test_storage_maintenance_dry_run_reports_without_vacuum(monkeypatch) -> None:
    calls: list[object] = []
    session = SimpleNamespace(rollback=lambda: calls.append("rollback"))

    monkeypatch.setattr(
        maintenance,
        "storage_footprint",
        lambda _session: _storage_payload(database_mib=12.5),
    )
    monkeypatch.setattr(
        maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda *_args, **_kwargs: calls.append("vacuum"),
    )

    payload = maintenance.ontology_storage_maintenance_report(
        session,  # type: ignore[arg-type]
        apply=False,
        table_names=("entities",),
    )

    assert calls == ["rollback"]
    assert payload["options"] == {
        "apply": False,
        "reindex": False,
        "rewrite": False,
        "rewrite_health_findings": False,
        "prune_stale_resolution_candidates": False,
        "tables": ["entities"],
        "rewrite_tables": [],
    }
    assert payload["before"]["database_mib"] == 12.5
    assert payload["before"]["maintenance_plan"] == {
        "vacuum_analyze_tables": ["entity_identifier_claims"],
        "reindex_tables": [],
        "rewrite_tables": [],
        "prune_stale_resolution_candidates": False,
        "commands": [
            {
                "action": "vacuum_analyze",
                "tables": ["entity_identifier_claims"],
                "command": (
                    "python -m backend.scripts.ontology.ontology_storage_maintenance "
                    "--apply --table entity_identifier_claims"
                ),
            }
        ],
    }
    assert payload["after"] is None


def test_storage_maintenance_apply_runs_vacuum_and_reports_after(monkeypatch) -> None:
    calls: list[object] = []
    session = SimpleNamespace()
    payloads = iter(
        [
            _storage_payload(database_mib=12.5),
            _storage_payload(database_mib=10.0),
        ]
    )

    monkeypatch.setattr(maintenance, "storage_footprint", lambda _session: next(payloads))
    monkeypatch.setattr(
        maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(table_names),
    )

    payload = maintenance.ontology_storage_maintenance_report(
        session,  # type: ignore[arg-type]
        apply=True,
        table_names=("entities", "entity_relationships"),
    )

    assert calls == [("entities", "entity_relationships")]
    assert payload["options"] == {
        "apply": True,
        "reindex": False,
        "rewrite": False,
        "rewrite_health_findings": False,
        "prune_stale_resolution_candidates": False,
        "tables": ["entities", "entity_relationships"],
        "rewrite_tables": [],
    }
    assert payload["before"]["database_mib"] == 12.5
    assert payload["after"]["database_mib"] == 10.0


def test_storage_maintenance_apply_reindex_runs_vacuum_reindex_vacuum(
    monkeypatch,
) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    session = SimpleNamespace()
    payloads = iter(
        [
            _storage_payload(database_mib=12.5),
            _storage_payload(database_mib=6.0),
        ]
    )

    monkeypatch.setattr(maintenance, "storage_footprint", lambda _session: next(payloads))
    monkeypatch.setattr(
        maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("vacuum", table_names)),
    )
    monkeypatch.setattr(
        maintenance,
        "reindex_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("reindex", table_names)),
    )

    payload = maintenance.ontology_storage_maintenance_report(
        session,  # type: ignore[arg-type]
        apply=True,
        reindex=True,
        table_names=("ontology_entity_contributions",),
    )

    assert calls == [
        ("vacuum", ("ontology_entity_contributions",)),
        ("reindex", ("ontology_entity_contributions",)),
        ("vacuum", ("ontology_entity_contributions",)),
    ]
    assert payload["options"] == {
        "apply": True,
        "reindex": True,
        "rewrite": False,
        "rewrite_health_findings": False,
        "prune_stale_resolution_candidates": False,
        "tables": ["ontology_entity_contributions"],
        "rewrite_tables": [],
    }
    assert payload["before"]["database_mib"] == 12.5
    assert payload["after"]["database_mib"] == 6.0


def test_storage_maintenance_apply_rewrite_runs_explicit_table_rewrite(
    monkeypatch,
) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    session = SimpleNamespace()
    payloads = iter(
        [
            _storage_payload(database_mib=12.5),
            _storage_payload(database_mib=6.0),
        ]
    )

    monkeypatch.setattr(maintenance, "storage_footprint", lambda _session: next(payloads))
    monkeypatch.setattr(
        maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("vacuum", table_names)),
    )
    monkeypatch.setattr(
        maintenance,
        "rewrite_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("rewrite", table_names)),
    )

    payload = maintenance.ontology_storage_maintenance_report(
        session,  # type: ignore[arg-type]
        apply=True,
        rewrite=True,
        table_names=("ontology_property_provenance",),
    )

    assert calls == [
        ("vacuum", ("ontology_property_provenance",)),
        ("rewrite", ("ontology_property_provenance",)),
    ]
    assert payload["options"] == {
        "apply": True,
        "reindex": False,
        "rewrite": True,
        "rewrite_health_findings": False,
        "prune_stale_resolution_candidates": False,
        "tables": ["ontology_property_provenance"],
        "rewrite_tables": ["ontology_property_provenance"],
    }
    assert payload["after"]["database_mib"] == 6.0


def test_storage_maintenance_rewrite_health_findings_selects_flagged_tables(
    monkeypatch,
) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    session = SimpleNamespace()
    before = _storage_payload(database_mib=12.5)
    before["health_findings"] = [
        {
            "code": "storage_physical_footprint_per_row_high",
            "table": "ontology_property_provenance",
        }
    ]
    payloads = iter([before, _storage_payload(database_mib=6.0)])

    monkeypatch.setattr(maintenance, "storage_footprint", lambda _session: next(payloads))
    monkeypatch.setattr(
        maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("vacuum", table_names)),
    )
    monkeypatch.setattr(
        maintenance,
        "rewrite_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("rewrite", table_names)),
    )

    payload = maintenance.ontology_storage_maintenance_report(
        session,  # type: ignore[arg-type]
        apply=True,
        rewrite_health_findings=True,
        table_names=("entities", "ontology_property_provenance"),
    )

    assert calls == [
        ("vacuum", ("entities", "ontology_property_provenance")),
        ("rewrite", ("ontology_property_provenance",)),
    ]
    assert payload["options"] == {
        "apply": True,
        "reindex": False,
        "rewrite": False,
        "rewrite_health_findings": True,
        "prune_stale_resolution_candidates": False,
        "tables": ["entities", "ontology_property_provenance"],
        "rewrite_tables": ["ontology_property_provenance"],
    }


def test_storage_maintenance_apply_prunes_stale_resolution_candidates(
    monkeypatch,
) -> None:
    calls: list[object] = []
    session = SimpleNamespace(commit=lambda: calls.append("commit"))
    payloads = iter(
        [
            _storage_payload(database_mib=12.5),
            _storage_payload(database_mib=10.0),
        ]
    )

    monkeypatch.setattr(maintenance, "storage_footprint", lambda _session: next(payloads))
    monkeypatch.setattr(
        maintenance,
        "vacuum_analyze_storage_footprint_tables",
        lambda _session, *, table_names: calls.append(("vacuum", table_names)),
    )
    monkeypatch.setattr(
        maintenance,
        "prune_stale_resolution_candidate_rows",
        lambda _session: SimpleNamespace(
            candidate_rows=5,
            rows_pruned=5,
            batches=1,
            inactive_contract_non_review_rows=5,
            active_policy_unretained_non_review_rows=0,
            dry_run=False,
        ),
    )

    payload = maintenance.ontology_storage_maintenance_report(
        session,  # type: ignore[arg-type]
        apply=True,
        prune_stale_resolution_candidates=True,
        table_names=("entity_resolution_candidates",),
    )

    assert calls == ["commit", ("vacuum", ("entity_resolution_candidates",))]
    assert payload["options"] == {
        "apply": True,
        "reindex": False,
        "rewrite": False,
        "rewrite_health_findings": False,
        "prune_stale_resolution_candidates": True,
        "tables": ["entity_resolution_candidates"],
        "rewrite_tables": [],
    }
    assert payload["stale_candidate_prune"] == {
        "candidate_rows": 5,
        "rows_pruned": 5,
        "batches": 1,
        "inactive_contract_non_review_rows": 5,
        "active_policy_unretained_non_review_rows": 0,
        "dry_run": False,
    }


def test_storage_maintenance_defaults_to_all_tables() -> None:
    args = maintenance._parse_args([])

    assert tuple(args.table) == maintenance.STORAGE_FOOTPRINT_TABLES
    assert args.reindex is False
    assert args.rewrite is False
    assert args.rewrite_health_findings is False
    assert args.prune_stale_resolution_candidates is False


def test_storage_maintenance_parses_selected_tables() -> None:
    args = maintenance._parse_args(
        [
            "--reindex",
            "--rewrite-health-findings",
            "--lock-timeout-ms",
            "5000",
            "--table",
            "entities",
            "--table",
            "entity_relationships",
            "--prune-stale-resolution-candidates",
        ]
    )

    assert args.table == ["entities", "entity_relationships"]
    assert args.reindex is True
    assert args.rewrite_health_findings is True
    assert args.prune_stale_resolution_candidates is True
    assert args.lock_timeout_ms == 5000


def test_storage_maintenance_rewrite_requires_explicit_table() -> None:
    try:
        maintenance._parse_args(["--rewrite"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("--rewrite without explicit --table should fail")


def _storage_payload(*, database_mib: float) -> dict:
    return {
        "database_bytes": int(database_mib * 1_048_576),
        "database_mib": database_mib,
        "top_tables": [],
        "top_indexes": [],
        "tables": {},
        "candidate_retention": {},
        "health_findings": [
            {
                "code": "storage_estimated_dead_row_ratio_high",
                "table": "entity_identifier_claims",
            }
        ],
        "maintenance_plan": {
            "vacuum_analyze_tables": ["entity_identifier_claims"],
            "reindex_tables": [],
            "rewrite_tables": [],
            "prune_stale_resolution_candidates": False,
            "commands": [
                {
                    "action": "vacuum_analyze",
                    "tables": ["entity_identifier_claims"],
                    "command": (
                        "python -m backend.scripts.ontology.ontology_storage_maintenance "
                        "--apply --table entity_identifier_claims"
                    ),
                }
            ],
        },
    }
