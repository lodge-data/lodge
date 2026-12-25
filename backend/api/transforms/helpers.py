"""Shared helpers for transform HTTP routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import Session, col, select

from backend.api.deps import verify_asset_capability
from backend.api.transforms.contracts import (
    TransformExecutionMaterializationRef,
    TransformExecutionVersionRef,
    TransformLineageAssetRef,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.versions import AssetVersion
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind
from backend.modules.transforms.input_contract import (
    TransformInputContractError,
    validate_transform_inputs,
)
from backend.modules.transforms.operation_registry import (
    TransformOperationValidationError,
    normalize_operation_config_shape,
)

_DEFAULT_TRANSFORM_NAMES: dict[str, str] = {
    TransformKind.SQL.value: "Untitled SQL transform",
    TransformKind.PYTHON.value: "Untitled Python transform",
}


def verify_transform_access(
    session: Session,
    transform: Transform,
    user: AuthUser,
    required_capability: str,
) -> None:
    verify_asset_capability(
        session,
        project_id=transform.project_id,
        asset_kind=AssetKind.TRANSFORM,
        asset_id=transform.id,
        user=user,
        required_capability=required_capability,
        detail="Transform not found",
    )


def _next_default_transform_name(
    session: Session,
    *,
    project_id: uuid.UUID,
    transform_kind: str,
    requested_name: str,
) -> str:
    """Allocate a unique default transform name for quick-create flows."""

    base_name = _DEFAULT_TRANSFORM_NAMES.get(transform_kind)
    if requested_name != base_name:
        return requested_name

    existing_names = set(
        session.scalars(
            select(Transform.display_name).where(
                Transform.project_id == project_id,
                col(Transform.display_name).like(f"{base_name}%"),
            )
        ).all()
    )
    if base_name not in existing_names:
        return base_name

    suffix = 2
    while f"{base_name} {suffix}" in existing_names:
        suffix += 1
    return f"{base_name} {suffix}"


def _validate_inputs_or_422(
    session: Session,
    *,
    project_id: uuid.UUID,
    inputs: list[dict[str, Any]],
) -> None:
    try:
        validate_transform_inputs(
            session,
            project_id=project_id,
            inputs=inputs,
        )
    except TransformInputContractError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def _validate_operation_or_422(
    *,
    transform_kind: str,
    operation_kind: str,
    operation_config: dict[str, Any],
) -> dict[str, Any]:
    try:
        normalized_config = normalize_operation_config_shape(
            transform_kind=transform_kind,
            operation_kind=operation_kind,
            operation_config=operation_config,
        )
    except TransformOperationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return normalized_config


def _datatable_ref(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_id: uuid.UUID,
    fallback: str,
) -> TransformLineageAssetRef:
    table = visible_scoped_row_or_none(session, DataTable, asset_id)
    return TransformLineageAssetRef(
        kind=AssetKind.DATATABLE.value,
        id=asset_id,
        name=table.display_name
        if table is not None and table.project_id == project_id
        else fallback,
    )


def _transform_input_refs(session: Session, transform: Transform) -> list[TransformLineageAssetRef]:
    refs: list[TransformLineageAssetRef] = []
    for entry in transform.inputs or []:
        if not isinstance(entry, dict):
            continue
        raw_kind = entry.get("kind")
        raw_id = entry.get("id")
        if raw_kind != AssetKind.DATATABLE.value:
            continue
        try:
            asset_id = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            continue
        fallback = str(entry.get("name") or "Data table")
        refs.append(
            _datatable_ref(
                session,
                project_id=transform.project_id,
                asset_id=asset_id,
                fallback=fallback,
            )
        )
    return refs


def _transform_output_ref(
    session: Session, transform: Transform
) -> TransformLineageAssetRef | None:
    if (
        transform.output_asset_kind != AssetKind.DATATABLE.value
        or transform.output_asset_id is None
    ):
        return None
    return _datatable_ref(
        session,
        project_id=transform.project_id,
        asset_id=transform.output_asset_id,
        fallback="Transform output",
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _version_for_run(
    versions: list[AssetVersion],
    emitted_at: datetime,
) -> TransformExecutionVersionRef | None:
    run_at = _as_utc(emitted_at)
    for version in versions:
        if _as_utc(version.created_at) <= run_at:
            return TransformExecutionVersionRef(
                id=version.id,
                version_number=version.version_number,
                label=version.label,
                created_at=version.created_at,
            )
    return None


def _materialization_for_run(
    materializations: list[AssetMaterialization],
    emitted_at: datetime,
) -> TransformExecutionMaterializationRef | None:
    run_at = _as_utc(emitted_at)
    for materialization in materializations:
        if _as_utc(materialization.emitted_at) <= run_at:
            metadata = materialization.metadata_json or {}
            raw_row_count = metadata.get("row_count")
            return TransformExecutionMaterializationRef(
                id=materialization.id,
                asset_kind=materialization.asset_kind,
                asset_id=materialization.asset_id,
                emitted_at=materialization.emitted_at,
                row_count=raw_row_count if isinstance(raw_row_count, int) else None,
            )
    return None
