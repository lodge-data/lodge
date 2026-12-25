"""Materialization finding payload coverage for ontology path audits."""

from __future__ import annotations

from backend.modules.ontology.e2e_path_audit.materialization_findings import (
    add_materialization_findings,
)


def test_source_health_findings_only_include_matching_status_details() -> None:
    findings: list[dict] = []

    add_materialization_findings(
        findings,
        {
            "source_health": {
                "unreadable_mappings": 1,
                "unknown_mappings": 1,
                "degraded_mappings": 1,
                "details": [
                    {"mapping_id": "unreadable", "status": "unreadable"},
                    {"mapping_id": "unknown", "status": "unknown"},
                    {"mapping_id": "degraded", "status": "degraded"},
                ],
            },
            "source_recovery": {
                "enabled": True,
                "active_problem_sources_scanned": 3,
                "recoverable_mappings": 1,
                "unrecoverable_mappings": 2,
                "recoverable_rows": 10,
            },
            "source_transaction_freshness": {},
            "inactive_mapping_outputs": {},
            "latest_mapping_status": [],
        },
    )

    by_code = {finding["code"]: finding for finding in findings}
    assert by_code["active_mapping_sources_unreadable"]["details"] == [
        {"mapping_id": "unreadable", "status": "unreadable"}
    ]
    assert by_code["active_mapping_sources_unknown"]["details"] == [
        {"mapping_id": "unknown", "status": "unknown"}
    ]
    assert by_code["active_mapping_sources_degraded"]["details"] == [
        {"mapping_id": "degraded", "status": "degraded"}
    ]


def test_blocked_projection_finding_ignores_retired_source_history() -> None:
    findings: list[dict] = []

    add_materialization_findings(
        findings,
        {
            "source_health": {},
            "source_transaction_freshness": {},
            "inactive_mapping_outputs": {},
            "latest_blocked_projection_scopes": {
                "summary": {
                    "latest_blocked_write_scopes": 5,
                    "latest_blocked_source_assets": 5,
                    "active_source_blocked_write_scopes": 0,
                    "active_source_blocked_assets": 0,
                },
                "by_source_lifecycle": [
                    {
                        "source_asset_kind": "datatable",
                        "source_lifecycle_status": "source_missing",
                        "write_scopes": 5,
                    }
                ],
            },
            "latest_mapping_status": [],
        },
    )

    assert not any(
        finding["code"] == "latest_projection_scopes_blocked" for finding in findings
    )


def test_blocked_projection_finding_reports_active_source_blocks() -> None:
    findings: list[dict] = []

    add_materialization_findings(
        findings,
        {
            "source_health": {},
            "source_transaction_freshness": {},
            "inactive_mapping_outputs": {},
            "latest_blocked_projection_scopes": {
                "summary": {
                    "latest_blocked_write_scopes": 6,
                    "latest_blocked_source_assets": 6,
                    "active_source_blocked_write_scopes": 1,
                    "active_source_blocked_assets": 1,
                },
                "by_source_lifecycle": [
                    {
                        "source_asset_kind": "datatable",
                        "source_lifecycle_status": "source_active",
                        "write_scopes": 1,
                    },
                    {
                        "source_asset_kind": "datatable",
                        "source_lifecycle_status": "source_missing",
                        "write_scopes": 5,
                    },
                ],
            },
            "latest_mapping_status": [],
        },
    )

    finding = next(
        finding
        for finding in findings
        if finding["code"] == "latest_projection_scopes_blocked"
    )
    assert finding["blocked_write_scopes"] == 6
    assert finding["active_source_blocked_write_scopes"] == 1
