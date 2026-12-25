"""Asset provenance scan service."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Set as AbstractSet
from typing import Any

from backend.api.asset_lineage.response import trace_response
from backend.api.asset_lineage.schemas import (
    ProvenanceCoverageGapOut,
    ProvenanceScanBucketOut,
    ProvenanceScanMarkOut,
    ProvenanceScanResponse,
    ProvenanceScanSummaryOut,
)
from backend.api.asset_lineage_graph.names import load_asset_names
from backend.api.asset_provenance_coverage import (
    coverage_for_asset,
    covered_units,
    current_unit_origin_classes,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    verify_asset_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.provenance_operations import (
    AI_ORIGIN_CLASSES,
    DOWNSTREAM_AI_ORIGIN_CLASSES,
    KNOWN_NON_AI_ORIGIN_CLASSES,
    ORIGIN_LEGACY_UNATTRIBUTED,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage import LineageDirection, owned_conversation_ids, trace_asset

_AI_DIRECT = {"ai_created", "ai_direct", "ai_sourced"}
_DOWNSTREAM_AI = {
    "ai_assisted_derived",
    "downstream_ai",
    "deterministic_derived",
    "asset_derived",
}
_DIRECT_BUCKET = "ai_direct"
_DOWNSTREAM_BUCKET = "downstream_ai"
_UNKNOWN_BUCKET = "unknown"
_ACTION_BUCKET = "action_only"


def run_provenance_scan(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser,
    depth: int = 6,
    max_nodes: int = 500,
    max_ms: int = 2000,
) -> ProvenanceScanResponse:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = get_or_404(session, Project, asset.project_id, "Asset not found")
        trace = trace_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            direction=LineageDirection.UPSTREAM,
            depth=depth,
            tenant_id=project.tenant_id,
            user=user,
            origin_project_id=asset.project_id,
            max_nodes=max_nodes,
            max_ms=max_ms,
        )
        refs = [(node.kind, node.id) for node in trace.nodes if node.accessible]
        names = load_asset_names(session, refs)
        visible_conversation_ids = owned_conversation_ids(
            session,
            [
                (AssetKind.CONVERSATION, edge.conversation_id)
                for edge in trace.edges
                if edge.conversation_id is not None
            ],
            user,
        )
        response_trace = trace_response(
            trace, names=names, visible_conversation_ids=visible_conversation_ids
        )
        coverage = coverage_for_asset(session, asset)
        current_unit_origins = current_unit_origin_classes(session, asset, coverage)

    marks: list[ProvenanceScanMarkOut] = []
    buckets: Counter[str] = Counter()
    unit_buckets: dict[str, set[str]] = {
        _DIRECT_BUCKET: set(),
        _DOWNSTREAM_BUCKET: set(),
        _UNKNOWN_BUCKET: set(),
        "known_non_ai": set(),
    }
    if coverage.enabled:
        for unit_key, origin_class in current_unit_origins.items():
            if origin_class in AI_ORIGIN_CLASSES:
                unit_buckets[_DIRECT_BUCKET].add(unit_key)
            elif origin_class in DOWNSTREAM_AI_ORIGIN_CLASSES:
                unit_buckets[_DOWNSTREAM_BUCKET].add(unit_key)
            elif origin_class in KNOWN_NON_AI_ORIGIN_CLASSES:
                unit_buckets["known_non_ai"].add(unit_key)
            elif origin_class == ORIGIN_LEGACY_UNATTRIBUTED:
                unit_buckets[_UNKNOWN_BUCKET].add(unit_key)
    node_names = {(node.kind, node.id): node.name for node in response_trace.nodes if node.name}
    for edge in response_trace.edges:
        ai_provenance = edge.ai_provenance
        origin_class, mark_type, traceability = _classify_edge(edge, ai_provenance)
        if origin_class == "action_only":
            buckets[_ACTION_BUCKET] += 1
        elif origin_class in _AI_DIRECT:
            buckets[_DIRECT_BUCKET] += 1
        elif origin_class in _DOWNSTREAM_AI:
            buckets[_DOWNSTREAM_BUCKET] += 1
        elif origin_class == "unknown":
            buckets[_UNKNOWN_BUCKET] += 1
        else:
            buckets[origin_class] += 1
        covered_unit_keys = covered_units(coverage, edge.target_locator)
        if origin_class in _AI_DIRECT:
            unit_buckets[_DIRECT_BUCKET].update(covered_unit_keys)
        elif origin_class in _DOWNSTREAM_AI:
            unit_buckets[_DOWNSTREAM_BUCKET].update(covered_unit_keys)
        elif origin_class == "unknown":
            unit_buckets[_UNKNOWN_BUCKET].update(covered_unit_keys)
        marks.append(
            ProvenanceScanMarkOut(
                edge_id=edge.id,
                locator=edge.target_locator,
                source_locator=edge.locator,
                origin_class=origin_class,
                mark_type=mark_type,
                traceability=traceability,
                edge_type=edge.edge_type,
                upstream_kind=edge.upstream_kind,
                upstream_id=edge.upstream_id,
                upstream_name=node_names.get((edge.upstream_kind, edge.upstream_id)),
                downstream_kind=edge.downstream_kind,
                downstream_id=edge.downstream_id,
                downstream_name=node_names.get((edge.downstream_kind, edge.downstream_id)),
                emitter_kind=edge.emitter_kind,
                model_id=edge.model_id,
                conversation_id=edge.conversation_id,
                created_by=edge.created_by,
                created_at=edge.created_at,
                ai_provenance=ai_provenance,
                coverage_units=len(covered_unit_keys) if coverage.enabled else 1,
                status_codes=edge.status_codes,
            )
        )

    if coverage.enabled:
        direct_units = unit_buckets[_DIRECT_BUCKET]
        downstream_units = unit_buckets[_DOWNSTREAM_BUCKET] - direct_units
        known_non_ai_units = unit_buckets["known_non_ai"]
        known_units = direct_units | downstream_units | known_non_ai_units
        unknown_units_set = (coverage.all_units - known_units) | unit_buckets[_UNKNOWN_BUCKET]
        denominator = len(coverage.all_units)
        ai_count = len(direct_units)
        downstream_count = len(downstream_units)
        unknown_count = len(unknown_units_set)
        coverage_gaps = _coverage_gaps(
            coverage_unit=coverage.unit,
            unit_keys=unknown_units_set,
            current_unit_origins=current_unit_origins,
        )
        basis = "asset_coverage_units"
    else:
        denominator = max(1, sum(count for key, count in buckets.items() if key != _ACTION_BUCKET))
        ai_count = buckets[_DIRECT_BUCKET]
        downstream_count = buckets[_DOWNSTREAM_BUCKET]
        unknown_count = buckets[_UNKNOWN_BUCKET]
        coverage_gaps = []
        basis = "recorded_lineage_edges"

    bucket_rows = [
        _bucket(_DIRECT_BUCKET, "Direct AI", ai_count, denominator),
        _bucket(_DOWNSTREAM_BUCKET, "Downstream of AI", downstream_count, denominator),
        _bucket(_UNKNOWN_BUCKET, "Unknown", unknown_count, denominator),
        _bucket(_ACTION_BUCKET, "Agent actions", buckets[_ACTION_BUCKET], max(1, len(marks))),
    ]
    exact_mark_count = sum(1 for mark in marks if mark.traceability == "exact")
    whole_asset_mark_count = sum(1 for mark in marks if mark.traceability == "whole_asset")
    return ProvenanceScanResponse(
        asset_kind=kind,
        asset_id=asset_id,
        summary=ProvenanceScanSummaryOut(
            ai_percent=_pct(ai_count, denominator),
            downstream_ai_percent=_pct(downstream_count, denominator),
            unknown_percent=_pct(unknown_count, denominator),
            exact_mark_count=exact_mark_count,
            whole_asset_mark_count=whole_asset_mark_count,
            action_record_count=buckets[_ACTION_BUCKET],
            total_mark_count=len(marks),
            basis=basis,
            coverage_unit=coverage.unit,
            total_units=len(coverage.all_units) if coverage.enabled else denominator,
            ai_units=ai_count,
            downstream_ai_units=downstream_count,
            unknown_units=unknown_count,
        ),
        buckets=bucket_rows,
        marks=marks,
        coverage_gaps=coverage_gaps,
        statuses=response_trace.statuses,
    )


def _classify_edge(edge: Any, ai_provenance: dict | None) -> tuple[str, str, str]:
    if ai_provenance:
        origin_class = _safe_str(ai_provenance.get("origin_class"))
        mark_type = _safe_str(ai_provenance.get("mark_type")) or "unknown"
        traceability = _safe_str(ai_provenance.get("traceability")) or _traceability(
            edge.target_locator
        )
        if origin_class:
            return origin_class, mark_type, traceability
    if edge.edge_type == "agent_action":
        return "action_only", "action", _traceability(edge.target_locator)
    if edge.edge_type == "generated_from":
        return "ai_direct", "content", _traceability(edge.target_locator)
    if edge.emitter_kind == "agent":
        if edge.edge_type in {"cites", "quotes_from", "summarizes", "evidence_for"}:
            return "ai_sourced", "content", _traceability(edge.target_locator)
        return "downstream_ai", "asset", _traceability(edge.target_locator)
    if edge.edge_type in {"derived_from", "produces", "edited_from"}:
        return "asset_derived", "asset", _traceability(edge.target_locator)
    return "unknown", "unknown", _traceability(edge.target_locator)


def _safe_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _traceability(locator: dict | None) -> str:
    if not locator:
        return "whole_asset"
    if locator.get("asset") is True or locator.get("workspace_path") == "document":
        if len(locator) == 1:
            return "whole_asset"
    return "exact"


def _pct(value: int, denominator: int) -> float:
    return round((value / max(1, denominator)) * 100, 1)


def _bucket(key: str, label: str, count: int, denominator: int) -> ProvenanceScanBucketOut:
    return ProvenanceScanBucketOut(
        key=key,
        label=label,
        count=count,
        percent=_pct(count, denominator),
    )


def _coverage_gaps(
    *,
    coverage_unit: str,
    unit_keys: AbstractSet[str],
    current_unit_origins: dict[str, str],
) -> list[ProvenanceCoverageGapOut]:
    rows: list[ProvenanceCoverageGapOut] = []
    for unit_key in sorted(unit_keys)[:25]:
        origin = current_unit_origins.get(unit_key)
        reason = (
            "Recorded as legacy/unattributed; rerun or backfill provenance for this location."
            if origin == ORIGIN_LEGACY_UNATTRIBUTED
            else "No current provenance row exists for this exact location."
        )
        rows.append(
            ProvenanceCoverageGapOut(
                unit_key=unit_key,
                locator=_locator_for_unit(coverage_unit, unit_key),
                reason=reason,
            )
        )
    return rows


def _locator_for_unit(coverage_unit: str, unit_key: str) -> dict | None:
    if coverage_unit == "paragraph":
        parts = unit_key.split(":")
        if len(parts) == 4 and parts[0] == "paragraph":
            try:
                return {
                    "paragraph_id": int(parts[1]),
                    "start_offset": int(parts[2]),
                    "end_offset": int(parts[3]),
                }
            except ValueError:
                return None
    if coverage_unit == "cell":
        if ":" in unit_key:
            sheet, cell = unit_key.split(":", 1)
            return {"sheet": sheet, "cell_addresses": [cell]}
    prefix_maps = {
        "network": {"entity": "entity_id"},
        "transform": {"step": "step", "input": "input_name", "output": "output_name"},
    }
    prefix, sep, value = unit_key.partition(":")
    key = prefix_maps.get(coverage_unit, {}).get(prefix)
    if not sep or key is None:
        return None
    return {key: value}
