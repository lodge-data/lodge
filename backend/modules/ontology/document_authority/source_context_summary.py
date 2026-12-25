"""Aggregate bounded document authority source-context diagnostics."""

from __future__ import annotations

from typing import Any


def document_authority_source_context_summary(
    groups: list[dict[str, Any]],
) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    mapping_status_rows: dict[str, int] = {}
    entity_type_rows: dict[str, int] = {}
    groups_with_other_context = 0
    groups_without_other_context = 0
    entities_with_other_context = 0
    entities_without_other_context = 0
    other_rows = 0
    repair_plan = _empty_repair_plan()
    for group in groups:
        status = group.get("source_context_status") or {}
        code = str(status.get("code") or "unknown")
        entity_count = int(group.get("sample_entity_count") or 0)
        status_counts[code] = status_counts.get(code, 0) + 1
        other_context = status.get("other_source_context") or {}
        context_rows = int(other_context.get("rows") or 0)
        if context_rows > 0:
            groups_with_other_context += 1
            entities_with_other_context += entity_count
            other_rows += context_rows
        elif code == "no_source_fact_rows":
            groups_without_other_context += 1
            entities_without_other_context += entity_count
        for mapping_status, row_count in (
            other_context.get("rows_by_mapping_status") or {}
        ).items():
            mapping_status_rows[mapping_status] = (
                mapping_status_rows.get(mapping_status, 0) + int(row_count or 0)
            )
        for entity_type, row_count in (
            other_context.get("rows_by_entity_type") or {}
        ).items():
            entity_type_rows[entity_type] = (
                entity_type_rows.get(entity_type, 0) + int(row_count or 0)
            )
        _add_repair_plan_group(repair_plan, group=group, other_context=other_context)
    return {
        "status_counts": dict(sorted(status_counts.items())),
        "groups_with_other_source_context": groups_with_other_context,
        "entities_with_other_source_context": entities_with_other_context,
        "no_source_fact_groups_without_other_context": groups_without_other_context,
        "no_source_fact_entities_without_other_context": entities_without_other_context,
        "other_source_context_rows": other_rows,
        "other_source_context_rows_by_mapping_status": dict(
            sorted(mapping_status_rows.items())
        ),
        "other_source_context_rows_by_entity_type": dict(sorted(entity_type_rows.items())),
        "source_context_repair_plan": _finalize_repair_plan(repair_plan),
    }


def _empty_repair_plan() -> dict[str, Any]:
    return {
        "active_non_spec_rows": 0,
        "inactive_rows_with_active_replacement": 0,
        "inactive_rows_without_active_replacement": 0,
        "groups_with_inactive_rows_without_active_replacement": 0,
        "entities_with_inactive_rows_without_active_replacement": 0,
        "active_non_spec_mapping_ids": set(),
        "inactive_mapping_ids_with_active_replacement": set(),
        "inactive_mapping_ids_without_active_replacement": set(),
        "top_mappings": {},
    }


def _add_repair_plan_group(
    repair_plan: dict[str, Any],
    *,
    group: dict[str, Any],
    other_context: dict[str, Any],
) -> None:
    entity_count = int(group.get("sample_entity_count") or 0)
    has_inactive_without_replacement = False
    repair_plan["active_non_spec_mapping_ids"].update(
        str(item) for item in other_context.get("active_non_spec_mapping_ids") or []
    )
    repair_plan["inactive_mapping_ids_with_active_replacement"].update(
        str(item)
        for item in other_context.get("inactive_mapping_ids_with_active_replacement") or []
    )
    repair_plan["inactive_mapping_ids_without_active_replacement"].update(
        str(item)
        for item in other_context.get("inactive_mapping_ids_without_active_replacement")
        or []
    )
    for mapping in other_context.get("mappings") or []:
        row_count = int(mapping.get("rows") or 0)
        if row_count <= 0:
            continue
        mapping_status = str(mapping.get("mapping_status") or "unknown")
        replacement_ids = [
            str(item) for item in mapping.get("active_replacement_mapping_ids") or []
        ]
        if mapping_status == "active":
            repair_plan["active_non_spec_rows"] += row_count
            repair_action = "refresh_source_context_specs"
        elif replacement_ids:
            repair_plan["inactive_rows_with_active_replacement"] += row_count
            repair_action = "refresh_active_replacement_projection"
        else:
            repair_plan["inactive_rows_without_active_replacement"] += row_count
            repair_action = "approve_or_reactivate_source_mapping"
            has_inactive_without_replacement = True
        key = "|".join(
            [
                str(mapping.get("mapping_id") or ""),
                str(mapping.get("mapping_status") or ""),
                str(mapping.get("entity_type") or ""),
            ]
        )
        item = repair_plan["top_mappings"].setdefault(
            key,
            {
                "mapping_id": mapping.get("mapping_id"),
                "mapping_name": mapping.get("mapping_name"),
                "mapping_status": mapping.get("mapping_status"),
                "datatable_id": mapping.get("datatable_id"),
                "entity_type": mapping.get("entity_type"),
                "rows": 0,
                "active_replacement_mapping_ids": replacement_ids,
                "recommended_action": repair_action,
            },
        )
        item["rows"] += row_count
    if has_inactive_without_replacement:
        repair_plan["groups_with_inactive_rows_without_active_replacement"] += 1
        repair_plan["entities_with_inactive_rows_without_active_replacement"] += (
            entity_count
        )


def _finalize_repair_plan(repair_plan: dict[str, Any]) -> dict[str, Any]:
    mappings = sorted(
        repair_plan["top_mappings"].values(),
        key=lambda item: (-int(item["rows"]), str(item.get("mapping_name") or "")),
    )
    return {
        "active_non_spec_rows": repair_plan["active_non_spec_rows"],
        "inactive_rows_with_active_replacement": repair_plan[
            "inactive_rows_with_active_replacement"
        ],
        "inactive_rows_without_active_replacement": repair_plan[
            "inactive_rows_without_active_replacement"
        ],
        "groups_with_inactive_rows_without_active_replacement": repair_plan[
            "groups_with_inactive_rows_without_active_replacement"
        ],
        "entities_with_inactive_rows_without_active_replacement": repair_plan[
            "entities_with_inactive_rows_without_active_replacement"
        ],
        "active_non_spec_mapping_ids": sorted(
            repair_plan["active_non_spec_mapping_ids"]
        ),
        "inactive_mapping_ids_with_active_replacement": sorted(
            repair_plan["inactive_mapping_ids_with_active_replacement"]
        ),
        "inactive_mapping_ids_without_active_replacement": sorted(
            repair_plan["inactive_mapping_ids_without_active_replacement"]
        ),
        "top_mappings": mappings[:5],
    }


__all__ = ["document_authority_source_context_summary"]
