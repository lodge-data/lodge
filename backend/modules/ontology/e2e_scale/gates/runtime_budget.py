"""Runtime budget gates for ontology scale harness stages."""

from __future__ import annotations

from typing import Any


def runtime_budget_failures(
    *,
    stage_timings: dict[str, float],
    audit: dict[str, Any],
    resolution: list[dict[str, Any]],
    projection_validation: dict[str, Any],
    fixture: dict[str, Any],
    max_stage_seconds: dict[str, float],
    max_fixture_sql_stage_seconds: dict[str, float],
    max_audit_stage_seconds: dict[str, float],
    max_projection_stage_seconds: dict[str, float],
    max_resolution_stage_seconds: dict[str, float],
    max_semantic_materialization_stage_seconds: dict[str, float],
) -> list[str]:
    failures: list[str] = []
    failures.extend(
        _timing_budget_failures(
            timings=stage_timings,
            budgets=max_stage_seconds,
            label="stage",
        )
    )
    failures.extend(
        _timing_budget_failures(
            timings=dict(fixture.get("sql_stage_timings_sec") or {}),
            budgets=max_fixture_sql_stage_seconds,
            label="fixture SQL stage",
        )
    )
    failures.extend(
        _timing_budget_failures(
            timings=dict(audit.get("stage_timings_sec") or {}),
            budgets=max_audit_stage_seconds,
            label="audit stage",
        )
    )
    failures.extend(
        _timing_budget_failures(
            timings=dict(projection_validation.get("projection_stage_timings_sec") or {}),
            budgets=max_projection_stage_seconds,
            label="projection stage",
        )
    )
    failures.extend(
        _resolution_budget_failures(
            resolution=resolution,
            budgets=max_resolution_stage_seconds,
        )
    )
    failures.extend(
        _semantic_materialization_budget_failures(
            fixture=fixture,
            budgets=max_semantic_materialization_stage_seconds,
        )
    )
    return failures


def _resolution_budget_failures(
    *,
    resolution: list[dict[str, Any]],
    budgets: dict[str, float],
) -> list[str]:
    failures: list[str] = []
    for row in resolution:
        entity_type = str(row.get("entity_type") or "")
        timings = dict(row.get("stage_timings_sec") or {})
        for stage_name, elapsed in sorted(timings.items()):
            budget = _grouped_stage_budget(
                budgets,
                group=entity_type,
                stage_name=stage_name,
            )
            if budget is not None and float(elapsed) > budget:
                failures.append(
                    f"resolution stage {entity_type}.{stage_name} took "
                    f"{float(elapsed):.3f}s, exceeding budget {budget:.3f}s"
                )
    return failures


def _semantic_materialization_budget_failures(
    *,
    fixture: dict[str, Any],
    budgets: dict[str, float],
) -> list[str]:
    failures: list[str] = []
    semantic_fixture = dict(fixture.get("semantic_fact_lift") or {})
    materialization_runs = dict(semantic_fixture.get("materialization_runs") or {})
    for lane_name, run in sorted(materialization_runs.items()):
        failures.extend(
            _grouped_timing_budget_failures(
                timings=dict((run or {}).get("stage_timings_sec") or {}),
                budgets=budgets,
                group=str(lane_name),
                label="semantic materialization stage",
            )
        )
        semantic_lift_summary = dict(
            (run or {}).get("semantic_fact_lift_summary") or {}
        )
        failures.extend(
            _grouped_timing_budget_failures(
                timings=dict(semantic_lift_summary.get("stage_timings_sec") or {}),
                budgets=budgets,
                group=f"{lane_name}.semantic_fact_lift",
                label="semantic materialization stage",
            )
        )
    return failures


def _timing_budget_failures(
    *,
    timings: dict[str, float],
    budgets: dict[str, float],
    label: str,
) -> list[str]:
    failures: list[str] = []
    for stage_name, budget in sorted(budgets.items()):
        elapsed = timings.get(stage_name)
        if elapsed is not None and float(elapsed) > budget:
            failures.append(
                f"{label} {stage_name} took {float(elapsed):.3f}s, "
                f"exceeding budget {budget:.3f}s"
            )
    return failures


def _grouped_timing_budget_failures(
    *,
    timings: dict[str, float],
    budgets: dict[str, float],
    group: str,
    label: str,
) -> list[str]:
    failures: list[str] = []
    for stage_name, elapsed in sorted(timings.items()):
        budget = _grouped_stage_budget(
            budgets,
            group=group,
            stage_name=stage_name,
        )
        if budget is not None and float(elapsed) > budget:
            failures.append(
                f"{label} {group}.{stage_name} took {float(elapsed):.3f}s, "
                f"exceeding budget {budget:.3f}s"
            )
    return failures


def _grouped_stage_budget(
    budgets: dict[str, float],
    *,
    group: str,
    stage_name: str,
) -> float | None:
    for key in (
        f"{group}.{stage_name}",
        f"{group}:{stage_name}",
        f"*.{stage_name}",
        f"*:{stage_name}",
        stage_name,
    ):
        if key in budgets:
            return budgets[key]
    return None


__all__ = ["runtime_budget_failures"]
