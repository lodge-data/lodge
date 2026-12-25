"""Project-scoped transform list and filter-spec creation routes."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.transforms.contracts import FilterSpecPayload
from backend.api.transforms.helpers import _validate_inputs_or_422
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.models.transforms import Transform, TransformKind, TransformRead
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.transforms.filter_spec import (
    InvalidFilterSpecError,
    compile_filter_spec,
)
from backend.modules.versions import TransformSnapshotError, snapshot_transform

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/projects/{project_id}/transforms",
    tags=["transforms"],
)


@router.get("", response_model=list[TransformRead])
def list_project_transforms(
    project_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    include_source: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[TransformRead]:
    """Newest-first list of transforms in a project."""
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="asset.read.metadata"
        )
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=(
                ProjectPolicyOperation.ASSET_READ_CONTENT
                if include_source
                else ProjectPolicyOperation.ASSET_READ_METADATA
            ),
        )
        filters: list[Any] = [Transform.project_id == project_id]
        if not include_archived:
            filters.append(col(Transform.archived_at).is_(None))
        if include_source:
            stmt = (
                select(Transform)
                .where(*filters)
                .order_by(col(Transform.created_at).desc())
                .limit(limit)
                .offset(offset)
            )
            rows = list(session.scalars(stmt))
            return [TransformRead.model_validate(t) for t in rows]

        summary_columns: list[Any] = [
            Transform.schedule_cron,
            Transform.auto_rerun_on_upstream,
            Transform.last_run_at,
            Transform.published_version_id,
            Transform.published_at,
            Transform.published_by,
            Transform.id,
            Transform.project_id,
            Transform.display_name,
            Transform.description,
            Transform.kind,
            Transform.operation_kind,
            Transform.operation_config,
            Transform.inputs,
            Transform.output_asset_kind,
            Transform.output_asset_id,
            Transform.version,
            Transform.created_by,
            Transform.created_at,
            Transform.updated_at,
            Transform.archived_at,
        ]
        summary_rows = session.execute(
            sa.select(*summary_columns)
            .where(*filters)
            .order_by(col(Transform.created_at).desc())
            .limit(limit)
            .offset(offset)
        ).mappings()
        return [
            TransformRead(
                schedule_cron=row["schedule_cron"],
                auto_rerun_on_upstream=row["auto_rerun_on_upstream"],
                last_run_at=row["last_run_at"],
                published_version_id=row["published_version_id"],
                published_at=row["published_at"],
                published_by=row["published_by"],
                id=row["id"],
                project_id=row["project_id"],
                display_name=row["display_name"],
                description=row["description"],
                kind=row["kind"],
                operation_kind=row["operation_kind"],
                operation_config=row["operation_config"],
                source_code="",
                inputs=row["inputs"],
                output_asset_kind=row["output_asset_kind"],
                output_asset_id=row["output_asset_id"],
                version=row["version"],
                created_by=row["created_by"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                archived_at=row["archived_at"],
            )
            for row in summary_rows
        ]


@router.post(
    "/from-filter-spec",
    response_model=TransformRead,
    status_code=status.HTTP_201_CREATED,
)
def create_transform_from_filter_spec(
    project_id: uuid.UUID,
    body: FilterSpecPayload,
    user: AuthUser = Depends(get_current_user),
) -> TransformRead:
    """Compile a filter spec into a new ``kind=sql`` transform."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, required_capability="transform.write")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)

        try:
            compiled = compile_filter_spec(session, project_id=project_id, spec=body.spec)
        except InvalidFilterSpecError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        _validate_inputs_or_422(session, project_id=project_id, inputs=compiled.inputs)

        existing = session.execute(
            select(Transform).where(
                Transform.project_id == project_id,
                Transform.display_name == body.display_name,
            )
        ).first()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"A transform named {body.display_name!r} already exists in this project."),
            )

        t = Transform(
            id=uuid.uuid4(),
            project_id=project_id,
            display_name=body.display_name,
            description=body.description,
            kind=TransformKind.SQL.value,
            source_code=compiled.sql,
            inputs=compiled.inputs,
            created_by=actor_id,
        )
        session.add(t)
        session.flush()
        try:
            snapshot_transform(session, t.id, label="from_filter_spec", actor_id=actor_id)
        except TransformSnapshotError as exc:
            logger.exception("failed to capture v1 snapshot for transform %s", t.id)
            raise HTTPException(status_code=500, detail="snapshot failed") from exc
        publish_asset_created(
            session,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=t.id,
            project_id=t.project_id,
            tenant_id=t.tenant_id,
            actor_id=actor_id,
            payload={"name": t.display_name, "kind": t.kind},
        )
        session.commit()
        session.refresh(t)
        logger.info(
            "Transform created from filter spec: id=%s project=%s actor=%s",
            t.id,
            project_id,
            actor_id,
        )
        return TransformRead.model_validate(t)
