"""Column typing for sampled tabular ontology profiles."""

from __future__ import annotations

from typing import Any

from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.tabular_mapping.common import _DATE_TYPES, _NUMBER_TYPES


def property_type(datatable_type: Any) -> str:
    raw = str(datatable_type or "").upper()
    if any(token in raw for token in _NUMBER_TYPES):
        return "number"
    if "BOOL" in raw:
        return "boolean"
    if any(token in raw for token in _DATE_TYPES):
        return "date"
    return "string"


def profile_property_type(profile: TabularOntologyProfile, column_name: str) -> str:
    for column in profile.column_profiles:
        if column.get("name") != column_name:
            continue
        raw = str(column.get("property_type") or "string")
        return (
            raw
            if raw in {"string", "number", "boolean", "date", "datetime", "json", "url", "enum"}
            else "string"
        )
    return "string"


def column_profile_from_stats(column: dict[str, Any], stats: Any) -> dict[str, Any]:
    row_count = max(0, int(stats.row_count))
    non_null = int(stats.non_null_count)
    distinct = int(stats.distinct_non_null_count)
    return {
        "name": stats.column_name,
        "type": column.get("type"),
        "property_type": property_type(column.get("type")),
        "data_source": stats.data_source,
        "row_count": row_count,
        "non_null_count": non_null,
        "null_count": int(stats.null_count),
        "null_rate": (stats.null_count / row_count) if row_count else 0,
        "distinct_non_null_count": distinct,
        "distinct_rate": (distinct / row_count) if row_count else 0,
        "duplicate_non_null_count": int(stats.duplicate_non_null_count),
        "min_value": stats.min_value,
        "max_value": stats.max_value,
        "sample_values": stats.sample_values,
        "duplicate_value_sample": stats.duplicate_value_sample,
        "measured": row_count > 0,
    }


def reconcile_sampled_column_types(
    columns: dict[str, dict[str, Any]], sample: Any, overrides: dict | None
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Use observed text when a blank first chunk was inferred as a scalar.

    Profile only the authorized sample; never rewrite the table's metadata or
    override an operator-pinned type from incomplete or restricted evidence.
    """
    import pyarrow as pa

    result = dict(columns)
    warnings: list[str] = []
    pinned = overrides or {}
    for name, column in columns.items():
        if name in pinned or name not in sample.column_names:
            continue
        values = sample.column(name)
        if values.null_count == len(values) or property_type(column.get("type")) == "string":
            continue
        if pa.types.is_string(values.type) or pa.types.is_large_string(values.type):
            result[name] = {**column, "type": "TEXT"}
            warnings.append(f"{name}: sampled text differs from the registered type; using text")
    return result, warnings


def _candidate_keys(
    column_profiles: list[dict[str, Any]],
    row_count: int,
    *,
    sampled: bool = False,
) -> list[dict[str, Any]]:
    """Single-column key candidates from the profiled counts.

    ``sampled`` means the counts cover a prefix of the table, not all of
    it. Uniqueness within a sample is not uniqueness, and a false key
    collapses distinct entities at materialization, so sampled evidence is
    named as such and scored below the candidate threshold: identity then
    comes from declared primary keys or the name heuristics instead.
    """

    candidates: list[dict[str, Any]] = []
    for profile in column_profiles:
        name = str(profile["name"])
        non_null = int(profile.get("non_null_count") or 0)
        distinct = int(profile.get("distinct_non_null_count") or 0)
        lower = name.lower()
        score = 0.0
        reasons: list[str] = []
        if row_count > 0 and non_null == row_count and distinct == row_count:
            score = 0.6 if sampled else 0.95
            reasons.append("unique_in_sample" if sampled else "unique_non_null")
        elif row_count > 0 and non_null == row_count and distinct / row_count >= 0.98:
            score = 0.5 if sampled else 0.8
            reasons.append("near_unique_in_sample" if sampled else "near_unique_non_null")
        if lower == "id" or lower.endswith("_id"):
            score += 0.05
            reasons.append("id_name")
        if score >= 0.75:
            candidates.append(
                {
                    "columns": [name],
                    "score": min(score, 0.99),
                    "reasons": reasons,
                    "distinct_non_null_count": distinct,
                }
            )
    candidates.sort(key=lambda c: (-float(c["score"]), c["columns"]))
    return candidates[:10]
