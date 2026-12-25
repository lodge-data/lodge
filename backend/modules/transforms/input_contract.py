"""Validation for transform input asset references.

``Transform.inputs`` is intentionally polymorphic JSON, so the database cannot
foreign-key each entry. This module is the API write-boundary check that keeps
those references tied to real project-scoped assets before an executor,
lineage walker, or dependency graph has to consume them.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.security.sql_safety import is_valid_data_table_name
from backend.core.transforms.input_resolution import is_query_input, validate_input_name
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind, model_for

_PLACEHOLDER_INPUT_ID = "<replace-with-datatable-id>"


class TransformInputContractError(ValueError):
    """Raised when an input entry does not reference a valid upstream asset."""


def validate_transform_inputs(
    session: Session,
    *,
    project_id: uuid.UUID,
    inputs: list[dict[str, Any]],
    allow_placeholders: bool = False,
) -> None:
    """Validate every transform input points at a real asset in ``project_id``.

    Template clones may carry placeholder slots until the operator binds them.
    Those placeholders are explicit (``_placeholder`` + sentinel id) and are
    only accepted when ``allow_placeholders`` is true.
    """
    seen: set[tuple[AssetKind, uuid.UUID]] = set()
    seen_queries: set[str] = set()

    for idx, entry in enumerate(inputs):
        if _is_placeholder(entry):
            if allow_placeholders:
                continue
            raise TransformInputContractError(f"inputs[{idx}] is an unbound template placeholder")

        if is_query_input(entry):
            query_key = _validate_query_input(session, project_id=project_id, entry=entry, idx=idx)
            if query_key in seen_queries:
                raise TransformInputContractError(
                    f"inputs[{idx}] duplicates query input {query_key}"
                )
            seen_queries.add(query_key)
            continue

        kind = _parse_kind(entry.get("kind"), idx)
        asset_id = _parse_asset_id(entry.get("id"), idx)
        key = (kind, asset_id)
        if key in seen:
            raise TransformInputContractError(
                f"inputs[{idx}] duplicates upstream {kind.value}:{asset_id}"
            )
        seen.add(key)

        model = model_for(kind)
        asset = session.get(model, asset_id)
        if asset is None:
            raise TransformInputContractError(
                f"inputs[{idx}] does not reference an asset in this project"
            )

        asset_project_id = getattr(asset, "project_id", None)
        if asset_project_id != project_id:
            raise TransformInputContractError(
                f"inputs[{idx}] does not reference an asset in this project"
            )
        if isinstance(asset, DataTable) and not is_valid_data_table_name(asset.pg_table_name):
            raise TransformInputContractError(
                f"inputs[{idx}] references a DataTable with an unsafe backing table name"
            )


def _is_placeholder(entry: dict[str, Any]) -> bool:
    return bool(entry.get("_placeholder")) and entry.get("id") == _PLACEHOLDER_INPUT_ID


def _parse_kind(value: Any, idx: int) -> AssetKind:
    try:
        return AssetKind(str(value))
    except ValueError as exc:
        valid = ", ".join(kind.value for kind in AssetKind)
        raise TransformInputContractError(
            f"inputs[{idx}].kind must be a known AssetKind: {valid}"
        ) from exc


def _parse_asset_id(value: Any, idx: int) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise TransformInputContractError(f"inputs[{idx}].id must be a valid UUID") from exc


def collect_transform_input_issues(
    session: Session,
    *,
    project_id: uuid.UUID,
    inputs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return per-input issues without raising.

    The write-boundary `validate_transform_inputs` raises on the first
    failure — fine for create/update where one bad entry rejects the
    whole payload. The read-time UI needs to know about every broken
    input simultaneously (an upstream got deleted, a referenced asset
    moved projects, etc.) so it can surface a per-input warning. This
    helper iterates the same checks but accumulates issues into a flat
    list that can be returned alongside the transform.
    """
    issues: list[dict[str, Any]] = []
    seen: set[tuple[AssetKind, uuid.UUID]] = set()
    seen_queries: set[str] = set()
    for idx, entry in enumerate(inputs):
        if _is_placeholder(entry):
            issues.append({"index": idx, "code": "placeholder", "message": "unbound placeholder"})
            continue
        if is_query_input(entry):
            try:
                query_key = _validate_query_input(
                    session,
                    project_id=project_id,
                    entry=entry,
                    idx=idx,
                )
            except TransformInputContractError as exc:
                issues.append({"index": idx, "code": "invalid_query", "message": str(exc)})
                continue
            if query_key in seen_queries:
                issues.append(
                    {
                        "index": idx,
                        "code": "duplicate",
                        "message": f"duplicates query input {query_key}",
                    }
                )
                continue
            seen_queries.add(query_key)
            continue
        try:
            kind = _parse_kind(entry.get("kind"), idx)
        except TransformInputContractError as exc:
            issues.append({"index": idx, "code": "invalid_kind", "message": str(exc)})
            continue
        try:
            asset_id = _parse_asset_id(entry.get("id"), idx)
        except TransformInputContractError as exc:
            issues.append({"index": idx, "code": "invalid_id", "message": str(exc)})
            continue
        key = (kind, asset_id)
        if key in seen:
            issues.append(
                {
                    "index": idx,
                    "code": "duplicate",
                    "message": f"duplicates upstream {kind.value}:{asset_id}",
                }
            )
            continue
        seen.add(key)
        model = model_for(kind)
        asset = session.get(model, asset_id)
        if asset is None:
            issues.append(
                {
                    "index": idx,
                    "code": "missing",
                    "message": "upstream asset no longer exists",
                }
            )
            continue
        asset_project_id = getattr(asset, "project_id", None)
        if asset_project_id != project_id:
            issues.append(
                {
                    "index": idx,
                    "code": "cross_project",
                    "message": "upstream asset belongs to a different project",
                }
            )
            continue
        if isinstance(asset, DataTable) and not is_valid_data_table_name(asset.pg_table_name):
            issues.append(
                {
                    "index": idx,
                    "code": "unsafe_table",
                    "message": "DataTable backing name is unsafe",
                }
            )
    return issues


def _validate_query_input(
    session: Session,
    *,
    project_id: uuid.UUID,
    entry: dict[str, Any],
    idx: int,
) -> str:
    kind = _parse_kind(entry.get("kind"), idx)
    if kind != AssetKind.DOCUMENT:
        raise TransformInputContractError(
            f"inputs[{idx}] query inputs currently support kind='document'"
        )
    try:
        name = validate_input_name(entry.get("name"))
    except ValueError as exc:
        raise TransformInputContractError(f"inputs[{idx}].name is invalid: {exc}") from exc
    where = entry.get("where")
    if where is None:
        where = entry.get("query") or {}
    if not isinstance(where, dict):
        raise TransformInputContractError(f"inputs[{idx}].where must be an object")
    connector_id = _optional_uuid(
        where.get("connector_id") or where.get("connector_config_id"),
        field=f"inputs[{idx}].where.connector_id",
    )
    if connector_id is not None:
        connector = session.get(ConnectorConfig, connector_id)
        if connector is None or connector.project_id != project_id:
            raise TransformInputContractError(
                f"inputs[{idx}] does not reference an asset in this project"
            )
    ids = where.get("ids")
    if ids is not None:
        if not isinstance(ids, list):
            raise TransformInputContractError(f"inputs[{idx}].where.ids must be an array")
        for raw in ids:
            doc_id = _optional_uuid(raw, field=f"inputs[{idx}].where.ids")
            if doc_id is None:
                raise TransformInputContractError(f"inputs[{idx}].where.ids must contain UUIDs")
            doc = session.get(Document, doc_id)
            if doc is None or doc.project_id != project_id:
                raise TransformInputContractError(
                    f"inputs[{idx}] does not reference an asset in this project"
                )
    if "metadata" in where and not isinstance(where["metadata"], dict):
        raise TransformInputContractError(f"inputs[{idx}].where.metadata must be an object")
    if "kind" in where and not isinstance(where["kind"], str):
        raise TransformInputContractError(f"inputs[{idx}].where.kind must be a string")
    if "processing_status" in where and not isinstance(where["processing_status"], str):
        raise TransformInputContractError(f"inputs[{idx}].where.processing_status must be a string")
    if "limit" in entry and (not isinstance(entry["limit"], int) or int(entry["limit"]) < 1):
        raise TransformInputContractError(f"inputs[{idx}].limit must be a positive integer")
    query_fingerprint = json.dumps(where, sort_keys=True, separators=(",", ":"), default=str)
    return f"{kind.value}:{name}:{query_fingerprint}"


def _optional_uuid(value: Any, *, field: str) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise TransformInputContractError(f"{field} must be a valid UUID") from exc


__all__ = [
    "TransformInputContractError",
    "collect_transform_input_issues",
    "validate_transform_inputs",
]
