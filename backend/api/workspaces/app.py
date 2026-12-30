"""CRUD for project-owned React app workspaces."""

from __future__ import annotations

import asyncio
import functools
import logging
import uuid

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.workspaces.address_search import router as address_search_router
from backend.api.workspaces.outbox import router as outbox_router
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause, visible_scoped_row_or_none
from backend.models.projects.projects import Project
from backend.models.workspaces.app import (
    AppWorkspace,
    AppWorkspaceCreate,
    AppWorkspaceDiagnosticsReport,
    AppWorkspaceFetchRequest,
    AppWorkspaceFetchResponse,
    AppWorkspaceRead,
    AppWorkspaceSummary,
    AppWorkspaceTimingReport,
    AppWorkspaceUpdate,
    AppWorkspaceUpdateResult,
    AppWorkspaceWriteResult,
)
from backend.modules.app_workspaces.compiler import AppSyntaxCheckUnavailable
from backend.modules.app_workspaces.older_copy_guard import AppWorkspaceOlderCopy
from backend.modules.app_workspaces.outbound_fetch import AppFetchRefused, app_fetch
from backend.modules.app_workspaces.preview_requests import (
    claim_preview_request,
    fulfil_preview_request,
)
from backend.modules.app_workspaces.private_dependencies import workspace_read
from backend.modules.app_workspaces.runtime_diagnostics import store_report
from backend.modules.app_workspaces.runtime_timing_report import TimingPayloadError
from backend.modules.app_workspaces.runtime_timings import read_timings, store_timings
from backend.modules.app_workspaces.service import (
    AppWorkspaceRevisionConflict,
    create_app_workspace,
    update_app_workspace,
)
from backend.modules.app_workspaces.source_changes import resolve_update_sources
from backend.modules.app_workspaces.static_analysis import analyze_sources, findings_guidance
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.assets.lifecycle_events import publish_asset_created

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])
router.include_router(address_search_router)
router.include_router(outbox_router)
logger = logging.getLogger(__name__)

# Brokered app fetches run on the shared threadpool. Bounded so a project whose
# allowlisted host has gone slow cannot occupy every worker thread and starve
# the ordinary database-backed routes of somewhere to run.
MAX_CONCURRENT_APP_FETCHES = 8
_fetch_semaphore = asyncio.Semaphore(MAX_CONCURRENT_APP_FETCHES)


def _written(session, row: AppWorkspace, addressed_id: uuid.UUID, user: AuthUser) -> dict:
    """The saved workspace plus the source review Lodge's own app agent receives."""

    findings = analyze_sources(row.source_files, row.dependencies)
    return {
        **workspace_read(session, row, addressed_id, user).model_dump(),
        "source_findings": [finding.as_dict() for finding in findings],
        "source_findings_guidance": findings_guidance(findings),
    }


def _workspace(session, workspace_id: uuid.UUID) -> AppWorkspace:
    row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
    if row is None:
        raise HTTPException(status_code=404, detail="App workspace not found")
    return row


@router.post("", response_model=AppWorkspaceWriteResult, status_code=status.HTTP_201_CREATED)
def create_workspace(
    body: AppWorkspaceCreate,
    user: AuthUser = Depends(get_current_user),
) -> AppWorkspaceWriteResult:
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "app.write")
        verify_project_irb_active(
            session,
            body.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        actor_id = parse_actor(user)
        row = create_app_workspace(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            name=body.name,
            description=body.description,
            source_files=body.source_files,
            source_directories=body.source_directories,
            dependencies=body.dependencies,
        )
        publish_asset_created(
            session,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            actor_id=actor_id,
            payload={"name": row.name},
        )
        session.commit()
        session.refresh(row)
        return AppWorkspaceWriteResult(**_written(session, row, row.id, user))


@router.get("", response_model=list[AppWorkspaceSummary])
def list_workspaces(
    project_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[AppWorkspaceSummary]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        statement = select(AppWorkspace).where(
            AppWorkspace.project_id == project_id,
            branch_scope_clause(AppWorkspace),
        )
        if not include_archived:
            statement = statement.where(col(AppWorkspace.archived_at).is_(None))
        statement = statement.order_by(col(AppWorkspace.updated_at).desc())
        return [AppWorkspaceSummary.model_validate(row) for row in session.exec(statement).all()]


@router.get("/{workspace_id}", response_model=AppWorkspaceRead)
def get_workspace(
    workspace_id: uuid.UUID,
    with_review: bool = Query(default=True, include_in_schema=False),
    user: AuthUser = Depends(get_current_user),
) -> AppWorkspaceRead:
    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.read",
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return workspace_read(session, row, workspace_id, user, with_review=with_review)


@router.patch(
    "/{workspace_id}",
    response_model=AppWorkspaceUpdateResult,
    summary="Edit an app workspace's files by sending only the changes",
)
def patch_workspace(
    workspace_id: uuid.UUID,
    body: AppWorkspaceUpdate,
    user: AuthUser = Depends(get_current_user),
) -> AppWorkspaceUpdateResult:
    """Edit app source by sending only what changes, never the whole app.

    Send `expected_revision` with `patch` (a standard unified diff, or the
    apply_patch envelope), `files_upsert` (whole contents of only the files you
    create or rewrite), `directories_upsert` and `delete_paths`; each request
    field documents its contract. The update is atomic: 409 names the current
    revision, and 422 describes a refused change, including invalid script syntax.
    """

    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.write",
        )
        verify_project_irb_active(
            session,
            row.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        report: dict[str, list[str]] = {"changed": [], "deleted": []}
        before = (row.revision, row.name, row.description)
        try:
            if body.expected_revision is not None and body.expected_revision != row.revision:
                # Before planning: a stale writer must hear "conflict", not a
                # patch error produced by running against someone else's tree.
                raise AppWorkspaceRevisionConflict(
                    f"revision conflict: expected {body.expected_revision}, current {row.revision}"
                )
            source_files, source_directories, dependencies = resolve_update_sources(row, body)
            row = update_app_workspace(
                session,
                workspace=row,
                actor_id=parse_actor(user),
                expected_revision=body.expected_revision,
                name=body.name,
                description=body.description,
                source_files=source_files,
                source_directories=source_directories,
                dependencies=dependencies,
                change_report=report,
                check_script_syntax=True,
                sent_whole=()
                if body.restore_older_files
                else (body.source_files or body.files_upsert or ()),
            )
        except (AppWorkspaceRevisionConflict, AppWorkspaceOlderCopy) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except AppSyntaxCheckUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
                headers={"Retry-After": "2"},
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(row)
        return AppWorkspaceUpdateResult(
            **_written(session, row, workspace_id, user),
            changed_files={
                path: len(row.source_files[path].encode("utf-8")) for path in report["changed"]
            },
            deleted_paths=report["deleted"],
            unchanged=before == (row.revision, row.name, row.description),
        )


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.write",
        )
        verify_project_irb_active(
            session,
            row.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        apply_asset_lifecycle(
            session,
            kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            project_id=row.project_id,
            action="archive",
            actor_id=parse_actor(user),
        )
        session.commit()
        logger.info("Archived app workspace %s", workspace_id)


@router.post("/{workspace_id}/diagnostics", status_code=status.HTTP_202_ACCEPTED)
def report_diagnostics(
    workspace_id: uuid.UUID,
    body: AppWorkspaceDiagnosticsReport,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Record what the preview observed on its last run.

    The app runs in the operator's browser, so console output, thrown errors,
    compiler warnings, and what actually rendered exist nowhere the agent can
    reach. Without this the agent cannot tell a working app from a broken one.

    Gated as a write at editor, with the same IRB and export-control checks as
    every other mutation here: the report carries rendered page text and a
    screenshot of the running app, so it moves project content into the model
    path and must not outrun the policy that governs reading that content.
    """

    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.write",
        )
        verify_project_irb_active(
            session,
            row.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        if body.revision != row.revision:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Preview diagnostics revision conflict: "
                    f"reported {body.revision}, current {row.revision}"
                ),
            )
        revision, stored_id = row.revision, row.id  # the row the agent reads back by
    report = store_report(stored_id, body.model_dump(), revision=revision)
    fulfil_preview_request(stored_id, revision)
    return {"stored": True, "console_entries": len(report.get("console") or [])}


@router.post("/{workspace_id}/preview-requests/claim")
def claim_preview_run(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Hand the mounted app the run the agent asked for, at most once per request.

    The agent's run_preview used to reach the browser only through a chat
    block rendering live, so runs requested from background continuations or
    history reached nothing. The mounted app workspace polls this instead and
    runs the returned revision; the agent can then tell "no browser has the
    app open" from "the run is in progress".

    Gated exactly like the diagnostics report it leads to (``app.write`` with
    the write-side IRB and export-control checks): claiming makes this browser
    mount the app and send its rendered content into the model path. Only the
    request for the row's current revision is ever returned, and only to the
    operator who approved the run, so app code never starts in a colleague's
    tab under the colleague's identity.
    """

    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.write",
        )
        verify_project_irb_active(
            session,
            row.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        revision, stored_id = row.revision, row.id
    claimant = parse_actor(user)
    try:
        request = claim_preview_request(stored_id, revision, claimant=claimant)
    except Exception as exc:  # noqa: BLE001 - surfaced so the poller retries
        logger.warning("Could not claim preview request for %s", stored_id, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Preview run requests are temporarily unavailable",
        ) from exc
    if request is None:
        return {"request": None}
    return {"request": {"revision": request["revision"], "steps": request.get("steps") or []}}


@router.post("/{workspace_id}/timings", status_code=status.HTTP_202_ACCEPTED)
async def report_timings(
    workspace_id: uuid.UUID,
    body: AppWorkspaceTimingReport,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Record the latency aggregates an app host measured for its visitor.

    Gated at viewer (``app.read``): the people who run an app are the ones who
    can measure it, and they are not editors. The report moves no project
    content, only route templates, counts, sizes and histograms, so the IRB and
    export-control checks that guard content do not apply. A write the server
    cannot store is dropped and still answers 202: telemetry never fails the
    visitor's session.
    """

    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.read",
        )
        stored_id = row.id
    try:
        stored = await anyio.to_thread.run_sync(
            store_timings, stored_id, body.model_dump(exclude_none=True)
        )
    except TimingPayloadError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return {"stored": stored}


@router.get("/{workspace_id}/timings")
async def get_timings(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """What visitors of this app waited for, as 15 minute, 1 hour and 24 hour summaries.

    Aggregates only: there is no per-visitor or per-request record to read.
    Gated at editor (``app.write``) because the numbers describe how the app
    performs for everyone using it.
    """

    with get_session() as session:
        row = _workspace(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="app.write",
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        stored_id = row.id
    timings = await anyio.to_thread.run_sync(read_timings, stored_id)
    return {"workspace_id": str(workspace_id), "timings": timings}


@router.post("/fetch", response_model=AppWorkspaceFetchResponse)
async def fetch_for_app(
    body: AppWorkspaceFetchRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> AppWorkspaceFetchResponse:
    """Make one allowlisted outbound request on a running app's behalf.

    The preview frame is served with ``connect-src 'none'`` and stays that way:
    an app reaching the network directly from an opaque origin would leave no
    server-side record, and these apps render governed project data. Routing
    the request here makes the project's egress allowlist the authority.

    Scoped to the project rather than to one workspace because that is what
    actually decides the outcome: the allowlist is a project setting, and every
    app in a project may reach exactly the same hosts. Keying this on a
    workspace would imply a per-app policy that does not exist.

    Gated at viewer under the same read policy as the data bridge: an outbound
    request can carry project content, so it must not outrun the policy that
    governs reading that content. Whether the host may be reached at all is
    decided by the allowlist, not by this capability check.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

    try:
        # Off the event loop and behind a bound. app_fetch does real network
        # I/O against a host the operator allowlisted but does not control, so
        # a slow upstream would otherwise stall every other request this worker
        # is serving, for every tenant, until it timed out.
        async with _fetch_semaphore:
            result = await anyio.to_thread.run_sync(
                functools.partial(
                    app_fetch,
                    get_session,
                    project_id,
                    url=body.url,
                    method=body.method,
                    headers=body.headers,
                    body=body.body,
                )
            )
    except AppFetchRefused as exc:
        # 403, not 500: policy declined a well-formed request, and the reason
        # names the setting an operator can change.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    return AppWorkspaceFetchResponse(
        status=result.status,
        url=result.url,
        headers=result.headers,
        body=result.body,
        truncated=result.truncated,
    )


__all__ = ["router"]
