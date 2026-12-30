"""Build a saved hosted app for publication without transmitting its bundle to an agent."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, cast
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import cast as sql_cast
from sqlalchemy import literal
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import defer
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
)
from backend.api.oauth.config import public_origin
from backend.api.public_apps.publication_read import PublicAppPublicationState
from backend.api.public_apps.publication_read import publication_read as _read_publication
from backend.api.public_apps.publish_warnings import publish_warnings
from backend.api.public_apps.publishing import (
    PublicAppPublishRequest,
    PublicAppPublishSelection,
    _require_manage,
    _workspace_or_404,
    publish_publication,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.crypto import decrypt_string
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.modules.app_workspaces.compiler import JOB_TYPE
from backend.modules.app_workspaces.writeback import (
    warnings_of,
    workspace_review,
    workspace_warnings,
)
from backend.modules.assets import AssetKind
from backend.modules.public_apps import live_publication
from backend.modules.public_apps.content import (
    THEME_FIELD_DESCRIPTION,
    InvalidPublicAppContent,
    validate_theme,
)

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])


class AppBuildRequest(BaseModel):
    model_config = {"extra": "forbid"}
    revision: int = Field(ge=1, description="The exact saved Main revision to build.")
    theme: dict[str, Any] = Field(
        default_factory=lambda: {"mode": "system", "tone": "neutral", "tokens": {}},
        description=THEME_FIELD_DESCRIPTION,
    )


class AppBuildPublish(PublicAppPublishSelection):
    """The same selection as a bundle publish; the bundle is the build's own."""


class AppBuildPublicationRead(PublicAppPublicationState):
    url: str | None


def _published_result(state: PublicAppPublicationState) -> AppBuildPublicationRead:
    token = state.publication.token if state.publication else None
    origin = public_origin()
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
        valid = (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and parsed.path in {"", "/"}
        )
    except ValueError:
        valid = False
    subdomain_url = state.publication.subdomain_url if state.publication else None
    url = subdomain_url or (f"{origin}/a/{token}" if token and valid else None)
    return AppBuildPublicationRead(**state.model_dump(), url=url)


class AppBuildRead(BaseModel):
    job_id: uuid.UUID
    workspace_id: uuid.UUID
    revision: int
    status: str
    phase: str
    message: str
    error: str | None = None
    warnings: list[str] = []


def _job(
    session: Any,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser,
    *,
    lock: bool = False,
    include_output: bool = False,
) -> IngestionJob:
    if include_output:
        output_query = (
            select(IngestionJob)
            .where(IngestionJob.id == job_id)
            .execution_options(populate_existing=True)
        )
        job = session.exec(output_query.with_for_update() if lock else output_query).first()
    else:
        # Polling must not pull the compiled bundle out of Postgres each time.
        metadata_query = (
            select(
                IngestionJob,
                sql_cast(cast(Any, IngestionJob.result_details), JSONB).op("-")(
                    literal("encrypted_output")
                ),
            )
            .options(defer(cast(Any, IngestionJob.result_details)))
            .where(IngestionJob.id == job_id)
        )
        result = session.exec(metadata_query.with_for_update() if lock else metadata_query).first()
        job = result[0] if result else None
        if job is not None:
            set_committed_value(job, "result_details", result[1])
    if (
        job is None
        or job.job_type != JOB_TYPE
        or job.started_by != parse_actor(user)
        or (job.result_details or {}).get("workspace_id") != str(workspace_id)
    ):
        raise HTTPException(status_code=404, detail="App build not found")
    verify_project_capability(
        session, job.project_id, user, "project.read", detail="App build not found"
    )
    return job


def _read(job: IngestionJob) -> AppBuildRead:
    details = job.result_details or {}
    try:
        warnings = (
            json.loads(decrypt_string(details["encrypted_warnings"]))
            if details.get("encrypted_warnings")
            else []
        )
        error = (
            decrypt_string(details["encrypted_error"])
            if details.get("encrypted_error")
            else job.error_message
        )
    except (InvalidToken, ValueError) as exc:
        raise HTTPException(
            status_code=409, detail="Build details are unavailable; start a new build."
        ) from exc
    return AppBuildRead(
        job_id=job.id,
        workspace_id=uuid.UUID(details["workspace_id"]),
        revision=details["revision"],
        status=job.status,
        phase=details.get("phase", job.status),
        message=details.get("phase_label", job.status),
        error=error,
        warnings=warnings,
    )


@router.post("/{workspace_id}/publication/builds", response_model=AppBuildRead, status_code=202)
def start_app_publication_build(
    workspace_id: uuid.UUID,
    body: AppBuildRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> AppBuildRead:
    """Build an exact saved Main revision. Poll the returned job and publish when ready."""
    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        actor = _require_manage(session, workspace, user, request)
        # Only a person who may publish gets the theme (and its logo) parsed.
        try:
            theme = validate_theme(body.theme)
        except InvalidPublicAppContent as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Serialize starts for this app. A person can have one active build and
        # one saved output; replacing an old output is explicit in its status.
        session.refresh(workspace, with_for_update=True)
        earlier = session.exec(
            select(IngestionJob)
            .where(
                IngestionJob.project_id == workspace.project_id,
                IngestionJob.started_by == actor,
                IngestionJob.job_type == JOB_TYPE,
                col(IngestionJob.result_details)["workspace_id"].as_string() == str(workspace.id),
                col(IngestionJob.status).in_(["pending", "running", "complete"]),
            )
            .with_for_update()
        ).all()
        if any(row.status in {"pending", "running"} for row in earlier):
            raise HTTPException(
                status_code=409,
                detail="An app build is already running. Cancel it or wait for it to finish.",
            )
        if workspace.revision != body.revision:
            raise HTTPException(
                status_code=409,
                detail=f"App revision changed; current revision is {workspace.revision}.",
            )
        for old in earlier:
            details = dict(old.result_details or {})
            details.pop("encrypted_output", None)
            old.status = "expired"
            old.result_details = {
                **details,
                "phase": "expired",
                "phase_label": "Replaced by a newer build",
            }
            session.add(old)
        job = IngestionJob(
            project_id=workspace.project_id,
            tenant_id=workspace.tenant_id,
            started_by=actor,
            job_type=JOB_TYPE,
            status="pending",
            result_details={
                "workspace_id": str(workspace.id),
                "revision": body.revision,
                "theme": theme,
                "phase": "queued",
                "phase_label": "Waiting to build",
            },
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = job.id
        result = _read(job)
    try:
        from backend.workers.app_build import build_public_app

        build_public_app.send(str(job_id))
    except Exception as exc:
        with get_session() as session:
            failed = session.get(IngestionJob, job_id, with_for_update=True)
            if failed is not None and failed.status == "pending":
                failed.status = "failed"
                failed.error_message = "Could not enqueue the app build."
                failed.completed_at = datetime.now(timezone.utc)
                failed.result_details = {
                    **(failed.result_details or {}),
                    "phase": "failed",
                    "phase_label": "Build could not start",
                }
                session.add(failed)
                session.commit()
        raise HTTPException(
            status_code=503, detail=f"Could not enqueue app build {job_id}."
        ) from exc
    return result


@router.get("/{workspace_id}/publication/builds/{job_id}", response_model=AppBuildRead)
def get_app_publication_build(
    workspace_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> AppBuildRead:
    """Read the build's progress, errors, and compiler warnings."""
    with get_session() as session:
        job = _job(session, workspace_id, job_id, user)
        workspace = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=job.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="app.read",
        )
        result = _read(job)
        if result.status == "complete" and result.revision == workspace.revision:
            result.warnings.extend(workspace_warnings(session, workspace, user))
            result.warnings.extend(
                publish_warnings(session, workspace, live_publication(session, workspace.id))
            )
        return result


@router.post("/{workspace_id}/publication/builds/{job_id}/cancel", response_model=AppBuildRead)
def cancel_app_publication_build(
    workspace_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> AppBuildRead:
    """Cancel a queued or running build and stop its compiler process."""
    with get_session() as session:
        job = _job(session, workspace_id, job_id, user, lock=True)
        workspace = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=job.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="app.read",
        )
        if job.status not in {"pending", "running"}:
            raise HTTPException(
                status_code=409, detail=f"Cannot cancel a build that is {job.status}."
            )
        job.status = "cancelled"
        job.completed_at = datetime.now(timezone.utc)
        job.result_details = {
            **(job.result_details or {}),
            "phase": "cancelled",
            "phase_label": "Build cancelled",
        }
        session.add(job)
        session.commit()
        return _read(job)


@router.post(
    "/{workspace_id}/publication/builds/{job_id}/publish", response_model=AppBuildPublicationRead
)
def publish_app_publication_build(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    request: Request,
    body: AppBuildPublish | None = None,
    user: AuthUser = Depends(get_current_user),
) -> AppBuildPublicationRead:
    """Publish a build after rechecking authority and the saved revision."""
    with get_session() as session:
        job = _job(session, workspace_id, job_id, user, include_output=True)
        workspace = _workspace_or_404(session, workspace_id)
        _require_manage(session, workspace, user, request)
        details = dict(job.result_details or {})
        if workspace.project_id != job.project_id:
            raise HTTPException(status_code=404, detail="App build not found")
        if job.status == "published":
            publication = live_publication(session, workspace_id)
            if (
                publication is None
                or str(publication.id) != details.get("publication_id")
                or publication.revision != details["revision"]
            ):
                raise HTTPException(
                    status_code=409, detail="This build is no longer the current publication."
                )
            review = workspace_review(session, workspace, user)
            return _published_result(
                PublicAppPublicationState(
                    publication=_read_publication(session, publication, user, with_token=True),
                    can_manage=True,
                    writeback_warnings=warnings_of(review),
                    writeback_review=review,
                )
            )
        if job.status != "complete" or not isinstance(details.get("encrypted_output"), str):
            raise HTTPException(status_code=409, detail="The app build is not ready to publish.")
        try:
            output = json.loads(decrypt_string(details["encrypted_output"]))
        except (InvalidToken, ValueError) as exc:
            raise HTTPException(
                status_code=409, detail="Build output is unavailable; start a new build."
            ) from exc
        publish_body = PublicAppPublishRequest(
            revision=details["revision"],
            javascript=output["javascript"],
            css=output["css"],
            theme=details["theme"],
            **(body or AppBuildPublish()).model_dump(),
        )
    published = publish_publication(
        workspace_id=workspace_id, body=publish_body, request=request, user=user
    )
    if published.publication is None:
        raise HTTPException(status_code=500, detail="Publication result is unavailable.")
    with get_session() as session:
        job = _job(session, workspace_id, job_id, user, lock=True, include_output=True)
        if job.status == "complete":
            details = dict(job.result_details or {})
            details.pop("encrypted_output", None)
            job.status = "published"
            job.result_details = {
                **details,
                "phase": "published",
                "phase_label": "Published",
                "publication_id": str(published.publication.id),
            }
            session.add(job)
            session.commit()
    return _published_result(published)
