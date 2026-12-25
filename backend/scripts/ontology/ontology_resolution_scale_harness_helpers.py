"""Helpers for the ontology resolution scale harness."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types import entity_unique_composite_key_specs
from backend.modules.ontology.tabular_mapping.sources.composite_key_repair import (
    CompositeKeyRepairError,
    apply_source_defined_composite_key_disambiguators,
)


def candidate_source_kind_counts(result: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for candidate in result.candidates:
        counts[candidate.source_kind] = counts.get(candidate.source_kind, 0) + 1
    if counts:
        return counts
    summary = dict((result.run.metadata_json or {}).get("candidate_summary") or {})
    hard = dict(summary.get("hard_identifier") or {})
    composite = dict(summary.get("composite_key") or {})
    probabilistic = dict(summary.get("probabilistic") or {})
    _add_count(counts, "hard_identifier", hard.get("auto_merge"))
    _add_count(counts, "hard_identifier_conflict", hard.get("cannot_link"))
    _add_count(counts, "composite_key", composite.get("auto_merge"))
    _add_count(counts, "composite_key_conflict", composite.get("cannot_link"))
    scored_source_counts = dict(probabilistic.get("source_kind_counts") or {})
    if scored_source_counts:
        for source_kind, count in scored_source_counts.items():
            _add_count(counts, str(source_kind), count)
    else:
        _add_count(counts, "probabilistic_auto", probabilistic.get("auto_merge"))
        _add_count(counts, "cannot_link", probabilistic.get("cannot_link"))
        _add_count(
            counts,
            "probabilistic_sample",
            probabilistic.get("review_samples_stored"),
        )
    return counts


def auto_repair_source_composite_keys_from_run(
    session: Session,
    *,
    project: Project,
    contract: EntityResolutionContract,
    run_payload: dict[str, Any],
) -> list[dict[str, Any]]:
    gate = dict(run_payload.get("activation_gate") or {})
    metrics = dict(gate.get("metrics") or {})
    if not gate.get("blocked") or int(metrics.get("divergent_composite_key_blocks") or 0) <= 0:
        return []
    composite_summary = dict(run_payload.get("candidate_summary") or {}).get("composite_key")
    if not isinstance(composite_summary, dict):
        return []
    composite_stats = dict(composite_summary.get("composite_keys") or {})
    specs_by_name = {
        str(spec.get("name") or ""): spec for spec in entity_unique_composite_key_specs(contract)
    }
    repairs: list[dict[str, Any]] = []
    for key_name, stats in composite_stats.items():
        if not isinstance(stats, dict):
            continue
        property_path = _safe_disambiguating_property(stats)
        if property_path is None:
            continue
        mapping_id = _source_mapping_id(specs_by_name.get(str(key_name)))
        if mapping_id is None:
            continue
        try:
            repair = apply_source_defined_composite_key_disambiguators(
                session,
                mapping_id=mapping_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                property_paths=[property_path],
                key_name=str(key_name),
                dry_run=False,
                sync_contract=True,
            )
        except CompositeKeyRepairError:
            continue
        repair["source"] = "scale_harness_auto_repair"
        repair["diagnostic"] = {"divergent_payload_blocks": stats.get("divergent_payload_blocks")}
        repairs.append(repair)
    return repairs


def _safe_disambiguating_property(stats: dict[str, Any]) -> list[str] | None:
    divergent_blocks = int(stats.get("divergent_payload_blocks") or 0)
    if divergent_blocks <= 0:
        return None
    safe: list[dict[str, Any]] = []
    for item in stats.get("disambiguating_properties") or []:
        if not isinstance(item, dict):
            continue
        if int(item.get("resolved_divergent_blocks") or 0) < divergent_blocks:
            continue
        if int(item.get("largest_payload_variants_after") or 0) > 1:
            continue
        raw_path = item.get("property_path")
        if (
            isinstance(raw_path, list)
            and raw_path
            and all(isinstance(part, str) for part in raw_path)
        ):
            safe.append({"path": [str(part) for part in raw_path], "stats": item})
    if not safe:
        return None
    safe.sort(key=_disambiguator_rank)
    return list(safe[0]["path"])


def _disambiguator_rank(item: dict[str, Any]) -> tuple[int, int, int, str]:
    path = [str(part) for part in item["path"]]
    stats = dict(item["stats"])
    return (
        0 if _looks_identifier_like(path) else 1,
        int(stats.get("largest_payload_variants_after") or 0),
        int(stats.get("largest_split_values") or 0),
        ".".join(path),
    )


def _looks_identifier_like(path: list[str]) -> bool:
    normalized = [part.strip().lower() for part in path]
    return any(
        part in {"id", "key"}
        or part.endswith("_id")
        or part.endswith("_key")
        or part.endswith("_record_id")
        for part in normalized
    )


def _source_mapping_id(spec: dict[str, Any] | None) -> uuid.UUID | None:
    source = spec.get("source") if isinstance(spec, dict) else None
    if not isinstance(source, dict):
        return None
    raw = source.get("mapping_id")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def _add_count(counts: dict[str, int], key: str, value: Any) -> None:
    count = int(value or 0)
    if count > 0:
        counts[key] = counts.get(key, 0) + count
