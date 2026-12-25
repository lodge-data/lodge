"""Argument helpers for ontology scale probes."""

from __future__ import annotations

from backend.modules.ontology.e2e_scale.gates import OntologyE2EScaleGateConfig


def has_storage_budgets(config: OntologyE2EScaleGateConfig | None) -> bool:
    if config is None:
        return False
    return any(
        (
            config.max_database_mib is not None,
            bool(config.max_table_mib),
            bool(config.max_table_bytes_per_row),
            bool(config.max_table_index_to_heap_ratio),
            bool(config.max_table_estimated_dead_row_ratio),
        )
    )


def parse_budget_args(values: list[str]) -> dict[str, float]:
    budgets: dict[str, float] = {}
    for value in values:
        table_name, separator, raw_budget = value.partition("=")
        if not separator or not table_name or not raw_budget:
            raise SystemExit(f"invalid budget {value!r}; expected TABLE=NUMBER")
        try:
            budget = float(raw_budget)
        except ValueError as exc:
            raise SystemExit(f"invalid numeric budget {value!r}") from exc
        if budget < 0:
            raise SystemExit(f"invalid negative budget {value!r}")
        budgets[table_name] = budget
    return budgets


def parse_ratio_budget_args(values: list[str]) -> dict[str, float]:
    budgets = parse_budget_args(values)
    for table_name, ratio in budgets.items():
        if ratio > 1:
            raise SystemExit(
                f"invalid ratio budget {table_name}={ratio:g}; "
                "expected a number between 0 and 1"
            )
    return budgets
