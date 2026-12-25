"""Transform copy helpers for managed-pipeline node binding routes."""

from __future__ import annotations

import uuid
from copy import deepcopy
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import select

from backend.api.deps import verify_project_access
from backend.core.auth.base import AuthUser
from backend.models.pipelines import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.lineage import record_edge
from backend.modules.transforms.input_contract import (
    TransformInputContractError,
    validate_transform_inputs,
)
from backend.modules.versions import TransformSnapshotError, snapshot_transform


def _unique_transform_display_name(session, project_id: uuid.UUID, base_name: str) -> str:
    trimmed = base_name.strip() or "Copied transform"
    existing = set(
        session.scalars(
            select(Transform.display_name).where(Transform.project_id == project_id)
        ).all()
    )
    if trimmed not in existing:
        return trimmed
    copy_base = f"{trimmed} copy"
    if copy_base not in existing:
        return copy_base
    for index in range(2, 1000):
        candidate = f"{copy_base} {index}"
        if candidate not in existing:
            return candidate
    return f"{copy_base} {uuid.uuid4().hex[:8]}"


def _copyable_transform_inputs(
    session,
    *,
    source: Transform,
    target_project_id: uuid.UUID,
) -> list[dict[str, Any]]:
    inputs = [dict(entry) for entry in (source.inputs or []) if isinstance(entry, dict)]
    if source.project_id == target_project_id:
        return deepcopy(inputs)

    copied: list[dict[str, Any]] = []
    for entry in inputs:
        try:
            validate_transform_inputs(session, project_id=target_project_id, inputs=[entry])
        except TransformInputContractError:
            portable = _portable_transform_input_slot(entry)
            if portable is not None:
                copied.append(portable)
            continue
        copied.append(deepcopy(entry))
    if not copied:
        fallback = _fallback_transform_input_slot(source)
        if fallback is not None:
            copied.append(fallback)
    return copied


def _portable_transform_input_slot(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Preserve a runtime input slot without carrying foreign asset ids.

    Cross-project pipeline-node copies must not point at another project's
    DataTable, Document, or connector. The node can still be wired to upstream
    canvas outputs, so we keep only the slot shape the runtime needs to bind
    those outputs by name/kind.
    """

    kind = str(entry.get("kind") or "")
    if kind not in {AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value}:
        return None
    portable: dict[str, Any] = {"kind": kind}
    name = entry.get("name")
    if isinstance(name, str) and name.strip():
        portable["name"] = name.strip()
    limit = entry.get("limit")
    if isinstance(limit, int) and limit > 0:
        portable["limit"] = limit
    if kind == AssetKind.DOCUMENT.value:
        portable["mode"] = "query"
        raw_where = entry.get("where")
        where = raw_where if isinstance(raw_where, dict) else {}
        safe_where: dict[str, Any] = {}
        for key in ("kind", "processing_status", "metadata"):
            value = where.get(key)
            if key == "metadata":
                if isinstance(value, dict):
                    safe_where[key] = deepcopy(value)
            elif isinstance(value, str) and value.strip():
                safe_where[key] = value.strip()
        if safe_where:
            portable["where"] = safe_where
    return portable


def _fallback_transform_input_slot(source: Transform) -> dict[str, Any] | None:
    operation_config = source.operation_config or {}
    input_name = operation_config.get("input_name")
    if not isinstance(input_name, str) or not input_name.strip():
        input_name = "input_table"
    return {"kind": AssetKind.DATATABLE.value, "name": input_name.strip()}


def _copy_transform_for_pipeline_node(
    session,
    *,
    source: Transform,
    target_project: Project,
    actor_id: uuid.UUID | None,
) -> Transform:
    copied = Transform(
        id=uuid.uuid4(),
        tenant_id=target_project.tenant_id,
        project_id=target_project.id,
        display_name=_unique_transform_display_name(
            session,
            target_project.id,
            source.display_name,
        ),
        description=source.description,
        kind=source.kind,
        operation_kind=source.operation_kind,
        operation_config=deepcopy(source.operation_config or {}),
        source_code=source.source_code,
        inputs=_copyable_transform_inputs(
            session,
            source=source,
            target_project_id=target_project.id,
        ),
        schedule_cron=None,
        auto_rerun_on_upstream=False,
        created_by=actor_id,
    )
    session.add(copied)
    session.flush()
    try:
        snapshot_transform(session, copied.id, label="copied", actor_id=actor_id)
    except TransformSnapshotError as exc:
        raise HTTPException(status_code=500, detail="snapshot failed") from exc
    publish_asset_created(
        session,
        asset_kind=AssetKind.TRANSFORM,
        asset_id=copied.id,
        project_id=copied.project_id,
        tenant_id=copied.tenant_id,
        actor_id=actor_id,
        payload={
            "name": copied.display_name,
            "kind": copied.kind,
            "operation_kind": copied.operation_kind,
            "source_transform_id": str(source.id),
        },
    )
    if source.project_id == copied.project_id:
        record_edge(
            session,
            upstream_kind=AssetKind.TRANSFORM,
            upstream_id=source.id,
            downstream_kind=AssetKind.TRANSFORM,
            downstream_id=copied.id,
            edge_type="derived_from",
            edge_metadata={"reason": "pipeline_node_copy"},
            created_by=actor_id,
            tenant_id=target_project.tenant_id,
        )
    return copied


def _ensure_transform_can_be_copied(
    session,
    *,
    source: Transform,
    target_project: Project,
    user: AuthUser,
) -> None:
    source_project = verify_project_access(
        session, source.project_id, user, capability="pipeline.read"
    )
    if source.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Archived transforms cannot be copied into pipeline nodes.",
        )
    if (
        source_project.tenant_id is not None
        and target_project.tenant_id is not None
        and source_project.tenant_id != target_project.tenant_id
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Transforms cannot be copied between tenants.",
        )


def _localize_foreign_transform_node_specs(
    session,
    *,
    specs: list[ManagedPipelineNodeSpec],
    target_project: Project,
    user: AuthUser,
    actor_id: uuid.UUID | None,
) -> list[ManagedPipelineNodeSpec]:
    """Replace legacy cross-project transform refs with node-local copies."""

    localized: list[ManagedPipelineNodeSpec] = []
    for spec in specs:
        if spec.node_type != "transform_run":
            localized.append(spec)
            continue
        config = dict(spec.config or {})
        raw_transform_id = config.get("transform_id")
        if raw_transform_id is None:
            localized.append(spec)
            continue
        try:
            transform_id = uuid.UUID(str(raw_transform_id))
        except (TypeError, ValueError):
            localized.append(spec)
            continue
        transform = session.get(Transform, transform_id)
        if transform is None:
            localized.append(spec)
            continue
        if (
            transform.project_id == target_project.id
            and transform.tenant_id == target_project.tenant_id
        ):
            localized.append(spec)
            continue
        _ensure_transform_can_be_copied(
            session,
            source=transform,
            target_project=target_project,
            user=user,
        )
        copied = _copy_transform_for_pipeline_node(
            session,
            source=transform,
            target_project=target_project,
            actor_id=actor_id,
        )
        config.update(
            {
                "transform_id": str(copied.id),
                "transform_kind": copied.kind,
                "operation_kind": copied.operation_kind,
            }
        )
        localized.append(
            ManagedPipelineNodeSpec(
                node_key=spec.node_key,
                node_type=spec.node_type,
                display_name=f"Run {copied.display_name}",
                config=config,
                dependencies=spec.dependencies,
                position=spec.position,
                enabled=spec.enabled,
            )
        )
    return localized
