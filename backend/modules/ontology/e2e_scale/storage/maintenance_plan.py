"""Actionable maintenance plans for ontology storage health findings."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.e2e_scale.storage.tables import STORAGE_FOOTPRINT_TABLES


def storage_maintenance_plan(
    *,
    health_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return exact storage maintenance actions implied by health findings."""

    vacuum_tables = _finding_tables(
        health_findings,
        codes={"storage_estimated_dead_row_ratio_high"},
    )
    reindex_tables = _finding_tables(
        health_findings,
        codes={"storage_index_to_heap_ratio_high"},
    )
    rewrite_tables = _finding_tables(
        health_findings,
        codes={"storage_physical_footprint_per_row_high"},
    )
    prune_stale_candidates = any(
        finding.get("code") == "resolution_stale_non_review_candidates_retained"
        for finding in health_findings
    )
    return {
        "vacuum_analyze_tables": list(vacuum_tables),
        "reindex_tables": list(reindex_tables),
        "rewrite_tables": list(rewrite_tables),
        "prune_stale_resolution_candidates": prune_stale_candidates,
        "commands": _maintenance_commands(
            vacuum_tables=vacuum_tables,
            reindex_tables=reindex_tables,
            rewrite_tables=rewrite_tables,
            prune_stale_candidates=prune_stale_candidates,
        ),
    }


def _finding_tables(
    findings: list[dict[str, Any]],
    *,
    codes: set[str],
) -> tuple[str, ...]:
    tables = {
        str(finding["table"])
        for finding in findings
        if finding.get("code") in codes
        and finding.get("table") in STORAGE_FOOTPRINT_TABLES
    }
    return tuple(table_name for table_name in STORAGE_FOOTPRINT_TABLES if table_name in tables)


def _maintenance_commands(
    *,
    vacuum_tables: tuple[str, ...],
    reindex_tables: tuple[str, ...],
    rewrite_tables: tuple[str, ...],
    prune_stale_candidates: bool,
) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    if prune_stale_candidates:
        commands.append(
            {
                "action": "prune_stale_resolution_candidates",
                "tables": ["entity_resolution_candidates"],
                "command": (
                    "python -m backend.scripts.ontology.ontology_storage_maintenance "
                    "--apply --prune-stale-resolution-candidates"
                ),
            }
        )
    if vacuum_tables:
        commands.append(
            {
                "action": "vacuum_analyze",
                "tables": list(vacuum_tables),
                "command": _storage_maintenance_command(vacuum_tables),
            }
        )
    if reindex_tables:
        commands.append(
            {
                "action": "reindex",
                "tables": list(reindex_tables),
                "command": _storage_maintenance_command(reindex_tables, "--reindex"),
            }
        )
    if rewrite_tables:
        commands.append(
            {
                "action": "rewrite",
                "tables": list(rewrite_tables),
                "command": _storage_maintenance_command(rewrite_tables, "--rewrite"),
            }
        )
    return commands


def _storage_maintenance_command(
    table_names: tuple[str, ...],
    *flags: str,
) -> str:
    table_args = " ".join(f"--table {table_name}" for table_name in table_names)
    flag_args = " ".join(flags)
    suffix = f"{flag_args} {table_args}".strip()
    return (
        "python -m backend.scripts.ontology.ontology_storage_maintenance "
        f"--apply {suffix}"
    ).strip()
