"""Compute a sync preview for a connector.

A preview lists the connector's files (no downloads) and classifies each
into one of:
- new: never seen before
- modified: file exists with different last-modified time
- unchanged: file already synced and up to date
- failed_previously: file exists with processing_status='failed', will retry
- skipped_permanent: file was marked skipped_permanent (content-rejected)
- skipped_off: category mode is "off", file won't be touched

Aggregates per-category counts + total bytes, then estimates costs and
time based on the active embedding/agent models in the registry.

The dedup helpers (`build_existing_doc_index`, `compute_file_state`) are
also used by the connector sync worker to decide which files actually
need processing — keeping both paths in sync means "31 to process" in
the preview always equals 31 files downloaded during sync.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session

from backend.core.connectors.preview.breakdown import (
    _BYTES_PER_TOKEN,
    _EXTRACTION_OUTPUT_RATIO,
    _FILE_SAMPLE_PER_CATEGORY,
    _PARALLELISM,
    _SECONDS_PER_FILE_BY_CATEGORY,
    _empty_category_breakdown,
    _empty_folder_breakdown,
    _file_sample,
    _update_folder_breakdown,
)
from backend.core.connectors.preview.dedup import (
    compute_file_state,
)
from backend.core.connectors.preview.pricing import _model_summary
from backend.core.ingestion.categories import (
    ALL_CATEGORIES,
    classify,
    effective_ingest_config_for_folder,
    merge_with_defaults,
    normalize_ingest_overrides,
    resolve_ingest_mode_with_overrides,
)
from backend.core.ingestion.large_file_policy import (
    large_file_block_reason,
    missing_media_size_reason,
)
from backend.core.ingestion.structured_tables import structured_group_summaries
from backend.models.connectors.configs import ConnectorConfig

logger = logging.getLogger(__name__)


def compute_preview(
    session: Session,
    connector: ConnectorConfig,
    files_list: list,
    connector_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the per-category preview breakdown + cost/time estimates."""
    connector_config = (
        connector_config if connector_config is not None else connector.config_json or {}
    )
    ingest_config = merge_with_defaults(connector_config.get("ingest"))
    ingest_overrides = normalize_ingest_overrides(connector_config.get("ingest_overrides"))
    structured_groups = structured_group_summaries(files_list)

    # Pull all existing documents for this project up front so the
    # per-file lookup is O(1). Scoped by project_id, indexed.
    import backend.core.connectors.preview as preview_api

    existing_index = preview_api.build_existing_doc_index(
        session,
        connector.project_id,
        connector.id,
    )

    breakdown: dict[str, dict[str, Any]] = {
        cat: _empty_category_breakdown() for cat in ALL_CATEGORIES
    }
    folder_breakdown: dict[str, dict[str, Any]] = {"": _empty_folder_breakdown("")}

    transfer_bytes = 0
    for file_info in files_list:
        category = classify(file_info.mime_type, file_info.name)
        cat_data = breakdown[category]
        mode, override_route = resolve_ingest_mode_with_overrides(
            ingest_config,
            ingest_overrides,
            file_info,
            category,
        )

        if mode == "off":
            cat_data["skipped_off"] += 1
            cat_data["total_bytes"] += file_info.size
            if len(cat_data["files"]) < _FILE_SAMPLE_PER_CATEGORY:
                cat_data["files"].append(
                    _file_sample(
                        file_info,
                        "skipped_off",
                        effective_mode=mode,
                        override_route=override_route,
                    )
                )
            _update_folder_breakdown(folder_breakdown, file_info, category, "skipped_off")
            continue

        state = compute_file_state(file_info, existing_index)

        blocked_reason = None
        if mode == "register" and state in {"new", "modified", "failed_previously"}:
            blocked_reason = missing_media_size_reason(
                file_info.size, category, connector.connector_type
            ) or large_file_block_reason(
                file_info.size, file_info.content_hash, connector.connector_type
            )
            if blocked_reason:
                state = "blocked"
            else:
                transfer_bytes += file_info.size

        cat_data[state] += 1
        cat_data["total_bytes"] += file_info.size
        if state in {"new", "modified", "failed_previously"}:
            cat_data["bytes_to_process"] += file_info.size
        if len(cat_data["files"]) < _FILE_SAMPLE_PER_CATEGORY:
            sample = _file_sample(
                file_info,
                state,
                effective_mode=mode,
                override_route=override_route,
            )
            if blocked_reason:
                sample["reason"] = blocked_reason
            cat_data["files"].append(sample)
        _update_folder_breakdown(folder_breakdown, file_info, category, state)

    for folder in folder_breakdown.values():
        path = folder["path"]
        folder["effective_ingest"] = dict(
            effective_ingest_config_for_folder(connector_config, path)
        )
        folder["ingest_override"] = ingest_overrides["folders"].get(path)

    agent_model, embed_model, warnings = preview_api._resolve_pricing_models(session)
    embed_input_per_1m = (
        embed_model.input_price_per_1m if embed_model and embed_model.input_price_per_1m else 0.0
    )
    agent_input_per_1m = (
        agent_model.input_price_per_1m if agent_model and agent_model.input_price_per_1m else 0.0
    )
    agent_output_per_1m = (
        agent_model.output_price_per_1m if agent_model and agent_model.output_price_per_1m else 0.0
    )

    total_files_to_process = 0
    total_files_to_skip = 0
    total_bytes_to_process = 0
    total_cost_usd = 0.0
    total_seconds = 0.0

    for cat_name, cat_data in breakdown.items():
        files_to_process = cat_data["new"] + cat_data["modified"] + cat_data["failed_previously"]
        files_to_skip = (
            cat_data["unchanged"]
            + cat_data["skipped_off"]
            + cat_data["skipped_permanent"]
            + cat_data["blocked"]
        )
        total_files_to_process += files_to_process
        total_files_to_skip += files_to_skip

        if files_to_process == 0:
            continue

        process_bytes = cat_data["bytes_to_process"]
        total_bytes_to_process += process_bytes

        input_tokens = process_bytes // _BYTES_PER_TOKEN if cat_name == "documents" else 0
        cat_data["estimated_input_tokens"] = input_tokens

        if cat_name == "documents":
            embedding_cost = (input_tokens / 1_000_000) * embed_input_per_1m
            extraction_input_cost = (input_tokens / 1_000_000) * agent_input_per_1m
            output_tokens = int(input_tokens * _EXTRACTION_OUTPUT_RATIO)
            extraction_output_cost = (output_tokens / 1_000_000) * agent_output_per_1m
            extraction_cost = extraction_input_cost + extraction_output_cost
            cat_data["estimated_embedding_cost_usd"] = round(embedding_cost, 4)
            cat_data["estimated_extraction_cost_usd"] = round(extraction_cost, 4)
            total_cost_usd += embedding_cost + extraction_cost

        seconds = files_to_process * _SECONDS_PER_FILE_BY_CATEGORY.get(cat_name, 0.05)  # type: ignore[call-overload]
        total_seconds += seconds

    estimated_wallclock_seconds = max(
        int(total_seconds / _PARALLELISM + transfer_bytes / (8 * 1024**2)), 1
    )

    return {
        "by_category": breakdown,
        "totals": {
            "files_found": len(files_list),
            "files_to_process": total_files_to_process,
            "files_to_skip": total_files_to_skip,
            "total_bytes_to_process": total_bytes_to_process,
            "estimated_total_cost_usd": round(total_cost_usd, 4),
            "estimated_wallclock_seconds": estimated_wallclock_seconds,
        },
        "models": {
            "agent": _model_summary(agent_model),
            "embedding": _model_summary(embed_model),
        },
        "folder_tree": sorted(
            folder_breakdown.values(),
            key=lambda folder: (folder["path"] != "", folder["path"]),
        ),
        "warnings": warnings,
        "ingest_config": dict(ingest_config),
        "ingest_overrides": ingest_overrides,
        "structured_table_groups": structured_groups,
    }
