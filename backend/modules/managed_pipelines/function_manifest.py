"""Manifest validation and preview-asset shaping for function outputs."""

from __future__ import annotations

import uuid
from base64 import b64decode
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.access import load_project_ids
from backend.modules.managed_pipelines.node_roles import FUNCTION_OUTPUT_ROLE
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

_MAX_INLINE_OUTPUT_BYTES = 25 * 1024 * 1024


def _validate_output_manifest(
    session: Session,
    project: Project,
    manifest: dict[str, Any],
) -> list[dict[str, Any]]:
    outputs = manifest.get("outputs")
    if not isinstance(outputs, list):
        raise ManagedPipelineValidationError("function manifest must include outputs[]")
    validated: list[dict[str, Any]] = []
    for index, output in enumerate(outputs):
        if not isinstance(output, dict):
            raise ManagedPipelineValidationError(f"outputs[{index}] must be an object")
        asset_kind = output.get("asset_kind")
        asset_id = output.get("asset_id")
        role = output.get("role") or FUNCTION_OUTPUT_ROLE
        if not isinstance(asset_kind, str) or not asset_kind:
            raise ManagedPipelineValidationError(f"outputs[{index}].asset_kind is required")
        if asset_kind == AssetKind.DATATABLE.value and asset_id is None:
            raise ManagedPipelineValidationError(
                f"outputs[{index}] datatable output must include asset_id or rows[]"
            )
        has_inline_content = (
            output.get("content_base64") is not None or output.get("content") is not None
        )
        if asset_kind == AssetKind.FILE.value and asset_id is None and not has_inline_content:
            raise ManagedPipelineValidationError(
                f"outputs[{index}] file output must include asset_id, content_base64, or content"
            )
        if asset_kind == AssetKind.DOCUMENT.value and asset_id is None and not has_inline_content:
            raise ManagedPipelineValidationError(
                f"outputs[{index}] document output must include "
                "asset_id, content_base64, or content"
            )
        if asset_id is not None:
            try:
                parsed_asset_id = uuid.UUID(str(asset_id))
            except (TypeError, ValueError) as exc:
                raise ManagedPipelineValidationError(
                    f"outputs[{index}].asset_id must be a UUID"
                ) from exc
            try:
                kind = AssetKind(asset_kind)
            except ValueError as exc:
                raise ManagedPipelineValidationError(
                    f"outputs[{index}].asset_kind is not an addressable Lodge asset kind"
                ) from exc
            resolved_project_id = load_project_ids(session, [(kind, parsed_asset_id)]).get(
                (kind, parsed_asset_id)
            )
            if resolved_project_id != project.id:
                raise ManagedPipelineValidationError(
                    f"outputs[{index}].asset_id belongs to a different project"
                )
            asset_id = str(parsed_asset_id)
        item: dict[str, Any] = {
            "asset_kind": asset_kind,
            "asset_id": asset_id,
            "role": str(role),
        }
        display_name = output.get("display_name")
        if isinstance(display_name, str) and display_name:
            item["display_name"] = display_name[:256]
        row_count = output.get("row_count")
        if isinstance(row_count, int):
            item["row_count"] = row_count
        chunk_count = output.get("chunk_count")
        if isinstance(chunk_count, int):
            item["chunk_count"] = chunk_count
        size_bytes = output.get("size_bytes")
        if isinstance(size_bytes, int):
            item["size_bytes"] = size_bytes
        for key in ("filename", "content_type"):
            value = output.get(key)
            if isinstance(value, str) and value:
                item[key] = value[:256]
        validated.append(item)
    return validated


def _validate_preview_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    outputs = manifest.get("outputs")
    if not isinstance(outputs, list):
        raise ManagedPipelineValidationError("function manifest must include outputs[]")
    for index, output in enumerate(outputs):
        if not isinstance(output, dict):
            raise ManagedPipelineValidationError(f"outputs[{index}] must be an object")
        asset_kind = output.get("asset_kind")
        if not isinstance(asset_kind, str) or not asset_kind:
            raise ManagedPipelineValidationError(f"outputs[{index}].asset_kind is required")
        rows = output.get("rows")
        if rows is not None and (
            not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
        ):
            raise ManagedPipelineValidationError(f"outputs[{index}].rows must be objects")
        if (
            asset_kind in {AssetKind.FILE.value, AssetKind.DOCUMENT.value}
            and output.get("asset_id") is None
        ):
            _decode_inline_file_output(output, index=index, preview=True)
    return manifest


def _preview_columns(raw_columns: Any, rows: Any) -> list[str]:
    """Resolve the stable column order used by persisted output previews."""

    if isinstance(raw_columns, list):
        return [
            column for column in raw_columns if isinstance(column, str) and column.strip()
        ]
    if not isinstance(rows, list):
        return []
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in row:
            if not isinstance(key, str) or key in seen:
                continue
            seen.add(key)
            columns.append(key)
    return columns


def _decode_inline_file_output(
    output: dict[str, Any],
    *,
    index: int,
    preview: bool = False,
) -> tuple[bytes, str, str]:
    content_base64 = output.get("content_base64")
    raw_content = output.get("content")
    if isinstance(content_base64, str) and content_base64.strip():
        try:
            content = b64decode(content_base64, validate=True)
        except Exception as exc:
            raise ManagedPipelineValidationError(
                f"outputs[{index}].content_base64 must be valid base64"
            ) from exc
    elif isinstance(raw_content, str) and raw_content:
        content = raw_content.encode("utf-8")
    else:
        raise ManagedPipelineValidationError(
            f"outputs[{index}] must include content_base64 or content"
        )
    if not content:
        raise ManagedPipelineValidationError(f"outputs[{index}] file content is empty")
    if len(content) > _MAX_INLINE_OUTPUT_BYTES:
        mode = "preview" if preview else "output"
        raise ManagedPipelineValidationError(
            f"outputs[{index}] file {mode} exceeds {_MAX_INLINE_OUTPUT_BYTES} byte limit"
        )
    filename = str(output.get("filename") or output.get("display_name") or f"output-{index}")
    filename = Path(filename).name.strip()[:255] or f"output-{index}"
    content_type = str(output.get("content_type") or "application/octet-stream").strip()
    if not content_type or "/" not in content_type or len(content_type) > 256:
        raise ManagedPipelineValidationError(f"outputs[{index}].content_type is invalid")
    return content, filename, content_type


def _inline_output_columns(
    raw_columns: Any,
    rows: list[dict[str, Any]],
    *,
    index: int,
) -> list[str] | None:
    if raw_columns is None:
        if rows:
            return None
        raise ManagedPipelineValidationError(
            f"outputs[{index}].columns is required when rows[] is empty"
        )
    if not isinstance(raw_columns, list) or not all(
        isinstance(column, str) and column.strip() for column in raw_columns
    ):
        raise ManagedPipelineValidationError(
            f"outputs[{index}].columns must be a list of non-empty strings"
        )
    return [column.strip() for column in raw_columns]
