"""Governed 3D site models embedded in the ontology geographic pane."""

from __future__ import annotations

import mimetypes
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import text
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.site_model_access import (
    _load_site_model,
    _require_visible_files,
    _visible_site_model_entity,
)
from backend.api.network.site_model_spatial import router as spatial_router
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.files.persistence import create_file_asset
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ops.audit_log import record_event
from backend.core.spatial.site_model_scope import visible_site_model_query
from backend.core.spatial.site_model_time import site_model_observed_at
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.ontology.geo.site_model_archive import site_model_object_key
from backend.modules.ontology.geo.site_models import activate_site_model, site_model_asset_owner_id
from backend.modules.ontology.spatial.merged_identities import (
    PresentedSiteModel,
    next_site_model_version,
    present_site_models,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()


def _presented(session, model: SiteModelVersion) -> PresentedSiteModel:
    return present_site_models(session, project_id=model.project_id, models=[model])[model.id]


def _model_response(
    model: SiteModelVersion,
    *,
    presented: PresentedSiteModel,
    visible_asset_source_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """A site model as it answers now: a merged-away facility reads as its survivor."""

    return {
        "id": str(model.id),
        "project_id": str(model.project_id),
        "project_branch_id": str(model.project_branch_id) if model.project_branch_id else None,
        "facility_entity_id": str(presented.facility_entity_id),
        "source_file_id": str(model.source_file_id),
        "name": model.name,
        "version": presented.version,
        "source_format": model.source_format,
        "status": model.status,
        "observed_at": model.observed_at,
        "progress": model.progress,
        "error": model.error,
        "active": model.activated_at is not None,
        "root_url": (
            f"/network/site-models/{model.project_id}/{model.id}/assets/{model.manifest.get('root')}"
            if model.status == "ready" and model.manifest.get("root")
            else None
        ),
        "asset_source_model_id": (
            str(visible_asset_source_id) if model.status == "ready" else None
        ),
        "copyright": model.manifest.get("copyright"),
        "created_at": model.created_at,
        "activated_at": model.activated_at,
    }


router.include_router(spatial_router)


@router.get("/site-models/{project_id}")
def list_site_models(
    project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict[str, Any]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        rows = list(
            session.exec(
                visible_site_model_query().where(col(SiteModelVersion.project_id) == project_id)
            ).all()
        )
        presented = present_site_models(session, project_id=project.id, models=rows)
        entity_ids = {item.facility_entity_id for item in presented.values()}
        denied = hidden_ids(session, project.id, AssetKind.ENTITY, entity_ids)
        visible_rows = [row for row in rows if presented[row.id].facility_entity_id not in denied]
        visible_ids = {row.id for row in visible_rows}
        responses = []
        for row in visible_rows:
            try:
                asset_source_id = site_model_asset_owner_id(row)
            except ValueError:
                asset_source_id = None
            responses.append(
                _model_response(
                    row,
                    presented=presented[row.id],
                    visible_asset_source_id=(
                        asset_source_id if asset_source_id in visible_ids else None
                    ),
                )
            )
        return {"models": responses}


@router.post("/site-models/{project_id}", status_code=status.HTTP_202_ACCEPTED)
async def create_site_model(
    project_id: uuid.UUID,
    facility_entity_id: uuid.UUID = Form(...),
    name: str = Form(..., min_length=1, max_length=256),
    source: UploadFile = File(...),
    observed_at: datetime | None = Form(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    filename = PurePosixPath(source.filename or "").name
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in {".zip", ".glb"}:
        raise HTTPException(
            status_code=422,
            detail="Site models must be GLB files or 3D Tiles ZIP archives",
        )
    data = await source.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded site model is empty")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Site-model source exceeds the upload limit")
    try:
        represented_at = site_model_observed_at(observed_at)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        # A facility given as a merged member is modelled on its survivor.
        facility_entity_id = _visible_site_model_entity(
            session,
            project=project,
            entity_id=facility_entity_id,
            operation="write",
        ).id
        branch_id = current_project_branch_id()
        lock_key = f"site-model-version:{project_id}:{facility_entity_id}:{branch_id or 'main'}"
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))").bindparams(key=lock_key)
        )
        version = next_site_model_version(
            session,
            project_id=project_id,
            facility_entity_id=facility_entity_id,
            owner=branch_id,
        )
        file_asset = create_file_asset(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            created_by=parse_actor(user),
            data=data,
            filename=filename,
            content_type=("model/gltf-binary" if suffix == ".glb" else "application/zip"),
            name=name,
            metadata={"source": "site_model", "facility_entity_id": str(facility_entity_id)},
        )
        model = SiteModelVersion(
            tenant_id=project.tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            facility_entity_id=facility_entity_id,
            source_file_id=file_asset.id,
            created_by=parse_actor(user),
            name=name.strip(),
            version=version,
            source_format="glb" if suffix == ".glb" else "3d-tiles",
            observed_at=represented_at,
            progress={"stage": "queued", "completed": 0, "total": 0},
        )
        session.add(model)
        record_event(
            session=session,
            event_type="geo.site_model.create",
            actor=user,
            target_type="site_model",
            target_id=str(model.id),
            details={
                "project_id": str(project_id),
                "facility_entity_id": str(facility_entity_id),
                "version": model.version,
                "observed_at": model.observed_at.isoformat(),
            },
            required=True,
        )
        session.commit()
        session.refresh(model)
        from backend.workers.site_models import validate_site_model

        try:
            validate_site_model.send(str(model.id), str(branch_id) if branch_id else None)
        except Exception:
            model.status = "failed"
            model.error = "The site-model worker is unavailable"
            session.add(model)
            record_event(
                session=session,
                event_type="geo.site_model.enqueue",
                actor=user,
                outcome="failure",
                target_type="site_model",
                target_id=str(model.id),
                details={"project_id": str(project_id)},
                required=True,
            )
            session.commit()
            session.refresh(model)
        return _model_response(model, presented=_presented(session, model))


@router.post("/site-models/{model_id}/activate")
def activate_site_model_version(
    model_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict[str, Any]:
    with get_session() as session:
        model, _project, _caps = _load_site_model(
            session, model_id=model_id, user=user, required_capability="ontology.data.write"
        )
        try:
            activate_site_model(session, model=model)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="geo.site_model.activate",
            actor=user,
            target_type="site_model",
            target_id=str(model.id),
            details={"project_id": str(model.project_id), "version": model.version},
            required=True,
        )
        session.commit()
        session.refresh(model)
        return _model_response(model, presented=_presented(session, model))


@router.post("/site-models/{model_id}/deactivate")
def deactivate_site_model_version(
    model_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict[str, Any]:
    with get_session() as session:
        model, _project, _caps = _load_site_model(
            session, model_id=model_id, user=user, required_capability="ontology.data.write"
        )
        model.activated_at = None
        session.add(model)
        record_event(
            session=session,
            event_type="geo.site_model.deactivate",
            actor=user,
            target_type="site_model",
            target_id=str(model.id),
            details={"project_id": str(model.project_id)},
            required=True,
        )
        session.commit()
        session.refresh(model)
        return _model_response(model, presented=_presented(session, model))


@router.post("/site-models/{model_id}/cancel")
def cancel_site_model_version(
    model_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict[str, Any]:
    with get_session() as session:
        model, _project, _caps = _load_site_model(
            session, model_id=model_id, user=user, required_capability="ontology.data.write"
        )
        if model.status in {"queued", "validating"}:
            model.cancel_requested_at = datetime.now(timezone.utc)
            session.add(model)
            record_event(
                session=session,
                event_type="geo.site_model.cancel",
                actor=user,
                target_type="site_model",
                target_id=str(model.id),
                details={"project_id": str(model.project_id)},
                required=True,
            )
            session.commit()
            session.refresh(model)
        return _model_response(model, presented=_presented(session, model))


@router.get("/site-models/{project_id}/{model_id}/assets/{path:path}")
def read_site_model_asset(
    project_id: uuid.UUID,
    model_id: uuid.UUID,
    path: str,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        model, project, _caps = _load_site_model(
            session, model_id=model_id, user=user, required_capability="ontology.data.read"
        )
        if (
            model.project_id != project_id
            or model.status != "ready"
            or path not in set(model.manifest.get("paths", []))
        ):
            raise HTTPException(status_code=404, detail="Site-model asset not found")
        try:
            asset_owner_id = site_model_asset_owner_id(model)
            asset_owner = (
                model
                if asset_owner_id == model.id
                else session.exec(visible_site_model_query(asset_owner_id)).first()
            )
            if (
                asset_owner is None
                or asset_owner.project_id != model.project_id
                or asset_owner.tenant_id != model.tenant_id
                or asset_owner.status != "ready"
                or path not in set(asset_owner.manifest.get("paths", []))
            ):
                raise ValueError("site-model asset source is unavailable")
            _require_visible_files(
                session,
                project=project,
                file_ids={model.source_file_id, asset_owner.source_file_id},
            )
            from backend.core.middleware.tenant_context import tenant_scope

            with tenant_scope(asset_owner.tenant_id):
                payload = get_object_storage().get(site_model_object_key(asset_owner_id, path))
        except (ObjectNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="Site-model asset not found") from exc
        return Response(
            content=payload,
            media_type=mimetypes.guess_type(path)[0] or "application/octet-stream",
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )


__all__ = ["router"]
