"""Lifecycle service for governed 3D site-model versions."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.ontology.branch_visibility import owner_of
from backend.models.file_asset import FileAsset
from backend.models.knowledge.site_models import SiteModelVersion
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.geo.site_model_archive import (
    SiteModelArchiveError,
    site_model_archive_from_glb,
    store_validated_site_model,
    validate_site_model_archive,
)
from backend.modules.ontology.spatial.merged_identities import (
    present_site_models,
    site_models_presented_on,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy

logger = logging.getLogger(__name__)


def site_model_asset_owner_id(model: SiteModelVersion) -> uuid.UUID:
    """Return the immutable model whose validated objects render ``model``."""

    raw_owner_id = model.manifest.get("asset_source_model_id")
    if raw_owner_id is None:
        return model.id
    try:
        return uuid.UUID(str(raw_owner_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("site-model asset source is invalid") from exc


def execute_site_model_validation(session: Session, *, model_id: uuid.UUID) -> None:
    model = session.get(SiteModelVersion, model_id)
    if model is None or model.status not in {"queued", "validating"}:
        return
    model = ensure_working_copy(
        session, model, resource_kind="site_model", display_name=model.name
    )
    source = session.get(FileAsset, model.source_file_id)
    if source is None or source.deleted_at is not None or not source.blob_key:
        model.status = "failed"
        model.error = "Original site-model source is unavailable"
        session.add(model)
        return
    if model.cancel_requested_at is not None:
        model.status = "cancelled"
        model.progress = {"stage": "cancelled", "completed": 0, "total": 0}
        session.add(model)
        return

    storage = get_object_storage()
    model.status = "validating"
    model.error = None
    model.progress = {"stage": "validating", "completed": 0, "total": 0}
    session.add(model)
    session.commit()
    try:
        payload = storage.get(source.blob_key)
        archive = (
            site_model_archive_from_glb(payload)
            if model.source_format == "glb"
            else validate_site_model_archive(payload)
        )
        model.progress = {"stage": "extracting", "completed": 0, "total": len(archive.entries)}
        session.add(model)
        session.commit()

        def cancelled() -> bool:
            session.refresh(model)
            return model.cancel_requested_at is not None

        def progress(completed: int, total: int) -> None:
            model.progress = {"stage": "extracting", "completed": completed, "total": total}
            session.add(model)
            session.commit()

        keys = store_validated_site_model(
            storage,
            model_id=model.id,
            archive=archive,
            cancelled=cancelled,
            on_progress=progress,
        )
        model.status = "ready"
        model.progress = {"stage": "ready", "completed": len(keys), "total": len(keys)}
        model.manifest = {
            "root": archive.root,
            "paths": sorted(archive.entries),
            "copyright": archive.copyright,
        }
    except InterruptedError:
        model.status = "cancelled"
        model.progress = {"stage": "cancelled", "completed": 0, "total": 0}
    except SiteModelArchiveError as exc:
        model.status = "failed"
        model.error = str(exc)
        model.progress = {"stage": "failed", "completed": 0, "total": 0}
    except Exception:
        logger.exception("Site-model validation failed model_id=%s", model.id)
        model.status = "failed"
        model.error = "Site-model validation failed"
        model.progress = {"stage": "failed", "completed": 0, "total": 0}
    session.add(model)


def activate_site_model(
    session: Session,
    *,
    model: SiteModelVersion,
) -> None:
    """Make ``model`` the active version of the facility it answers for.

    Models stored under a merged-away facility answer for its survivor, so
    activating one deactivates the survivor's other versions on the branch.
    """

    if model.status != "ready":
        raise ValueError("Only a validated site model can be activated")
    facility_entity_id = present_site_models(session, project_id=model.project_id, models=[model])[
        model.id
    ].facility_entity_id
    for candidate in site_models_presented_on(
        session,
        project_id=model.project_id,
        facility_entity_id=facility_entity_id,
        owner=owner_of(model, session),
    ):
        candidate.activated_at = None
        session.add(candidate)
    model.activated_at = datetime.now(timezone.utc)
    session.add(model)


__all__ = [
    "activate_site_model",
    "execute_site_model_validation",
    "site_model_asset_owner_id",
]
