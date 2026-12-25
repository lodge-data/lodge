"""WOPI host endpoints — the surface Collabora calls back to.

Collabora's editor iframe is loaded from
``https://<lodge>/collabora/cool.html?WOPISrc=<host-url>&access_token=<jwt>``;
``<host-url>`` points at the routes here. Collabora server-to-server
hits us for CheckFileInfo, GetFile, PutFile, and the Lock cycle on
every editing session.

Authentication: every endpoint reads ``access_token`` from the query
string and verifies it via :func:`verify_session_token`. Collabora
sends the same token (the JWT we minted in
:mod:`backend.api.document_workspaces.edit_sessions`) back on every
call; mismatched workspace ↔ token combinations return 401 so a
leaked token for workspace A can't read workspace B's bytes.

Mount point: the router lives under ``/api/wopi/*`` like every other
Lodge route. The WOPI spec doesn't constrain the URL shape — Collabora
follows whatever absolute URL the host hands it via ``WOPISrc`` in the
iframe bootstrap, so nesting under ``/api`` is transparent.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status

from backend.api.deps import verify_asset_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.core.security.malware import MalwareScanError
from backend.core.wopi import (
    LockConflict,
    acquire_lock,
    build_check_file_info,
    get_lock,
    public_origin,
    refresh_lock,
    release_lock,
    verify_session_token,
)
from backend.core.wopi.blob_revisions import persist_new_docx_revision
from backend.core.wopi.seed import load_or_recover_docx_blob
from backend.core.wopi.tokens import WopiSessionClaims
from backend.models.access.users import User
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.export_admission import export_denials

from .wopi_scope import wopi_session

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/wopi", tags=["wopi"])

# Maximum docx upload accepted on PutFile. Matches the uno sidecar's
# ``_MAX_BYTES`` and Lodge's document attachment cap; well above the
# common 25 MB threshold most enterprise docx files stay under but
# below the size at which soffice consistently OOMs on a 2GB sidecar.
_MAX_DOCX_BYTES = 50 * 1024 * 1024

# Content type for the docx bytes the GetFile/PutFile endpoints round-
# trip. Collabora doesn't actually parse this header (it uses BaseFileName's
# extension from CheckFileInfo to dispatch the right app), but setting it
# correctly is hygiene for any future caller (curl, the agent, etc.).
_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _authorize(
    file_id: uuid.UUID,
    access_token: Optional[str],
) -> WopiSessionClaims:
    """Decode the WOPI session token and check it matches ``file_id``.

    Mismatched workspace ↔ token = 401 (not 403): WOPI's spec
    canonicalizes 401 as "your token is bad", and Collabora interprets
    it as "go re-authenticate"; returning 403 makes it think the user
    legitimately doesn't have access and surfaces a different error UI.
    """
    if not access_token:
        raise HTTPException(status_code=401, detail="missing access_token")
    claims = verify_session_token(access_token)
    if claims is None:
        raise HTTPException(status_code=401, detail="invalid or expired access_token")
    if claims.workspace_id != file_id:
        # The token was minted for a different workspace. Treating as
        # 401 (not 404) avoids leaking which workspaces exist.
        raise HTTPException(status_code=401, detail="token workspace mismatch")
    return claims


def _load_workspace(
    session,
    workspace_id: uuid.UUID,
    claims: WopiSessionClaims,
) -> DocumentWorkspace:
    # The file id Collabora holds is the one the session was opened with. Once
    # a save has forked the workspace into the checked-out branch, that id is
    # the logical (Main) id and only resolves through the branch-change link,
    # so a plain id lookup would hand every later call the stale Main row.
    workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
    if (
        workspace is None
        or workspace.archived_at is not None
        or workspace.project_id != claims.project_id
    ):
        raise HTTPException(status_code=404, detail="document workspace not found")
    principal = session.get(User, claims.user_id)
    if principal is None or not principal.is_active:
        raise HTTPException(status_code=401, detail="session principal is inactive")
    verify_asset_capability(
        session,
        project_id=workspace.project_id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE,
        asset_id=workspace.id,
        user=AuthUser(
            user_id=str(principal.id),
            email=principal.email,
            display_name=principal.display_name,
            is_admin=principal.is_admin,
            tenant_id=principal.tenant_id,
        ),
        required_capability=(
            "asset.write.content" if claims.mode == "write" else "asset.read.content"
        ),
        detail="document workspace not found",
    )
    return workspace


def _require_blob(workspace: DocumentWorkspace) -> str:
    """Workspace's blob_key is set only on workspaces that have been
    migrated to docx. Pre-migration BlockNote workspaces hit 404 on
    every WOPI path — they need to be migrated (by the cutover
    script) before they can be opened in Collabora."""
    if not workspace.blob_key:
        raise HTTPException(
            status_code=404,
            detail="workspace has no docx blob; migrate from BlockNote first",
        )
    return workspace.blob_key


# ---------------------------------------------------------------------------
# CheckFileInfo
# ---------------------------------------------------------------------------


@router.get("/files/{file_id}")
def check_file_info(
    file_id: uuid.UUID,
    access_token: Optional[str] = Query(default=None),
) -> dict:
    """First call Collabora makes on every editing session. Returns
    the file's metadata + the caller's capabilities. The spec is at
    https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/online/scenarios/checkfileinfo."""
    claims = _authorize(file_id, access_token)
    with wopi_session(claims) as session:
        workspace = _load_workspace(session, file_id, claims)
        return build_check_file_info(
            workspace=workspace,
            claims=claims,
            post_message_origin=public_origin(),
            export_allowed=_export_allowed(session, workspace, claims),
        )


def _export_allowed(session, workspace: DocumentWorkspace, claims: WopiSessionClaims) -> bool:
    """Whether the session's user may take the workspace out of the editor.

    WOPI calls carry no request principal, so the probe runs as the user the
    session token names. Any export restriction on the workspace or one of its
    fields disables the editor's export paths.
    """
    principal = AccessPrincipal("user", str(claims.user_id))
    with tenant_scope(workspace.tenant_id), principal_scope(principal):
        return not export_denials(
            session, workspace.project_id, AssetKind.DOCUMENT_WORKSPACE, [workspace.id]
        )


# ---------------------------------------------------------------------------
# GetFile — Collabora reads bytes from object storage via Lodge.
# ---------------------------------------------------------------------------


@router.get("/files/{file_id}/contents")
def get_file(
    file_id: uuid.UUID,
    access_token: Optional[str] = Query(default=None),
) -> Response:
    """Stream the workspace's current docx blob. Collabora calls this
    exactly once per editing session on open."""
    claims = _authorize(file_id, access_token)
    with wopi_session(claims) as session:
        workspace = _load_workspace(session, file_id, claims)
        _require_blob(workspace)
        try:
            data, recovered = load_or_recover_docx_blob(
                session,
                workspace,
                actor_id=claims.user_id,
                label="wopi: recover missing docx blob",
            )
        except Exception as exc:
            logger.exception("WOPI GetFile failed for workspace %s", file_id)
            raise HTTPException(status_code=500, detail="failed to read docx blob") from exc
        if recovered:
            session.commit()
            session.refresh(workspace)
        version = workspace.blob_etag or "v0"
    return Response(
        content=data,
        media_type=_DOCX_CONTENT_TYPE,
        headers={"X-WOPI-ItemVersion": version},
    )


# ---------------------------------------------------------------------------
# PutFile — Collabora writes new bytes (save). The hot path of WOPI.
# ---------------------------------------------------------------------------


@router.post("/files/{file_id}/contents")
async def put_file(
    file_id: uuid.UUID,
    request: Request,
    access_token: Optional[str] = Query(default=None),
    x_wopi_lock: Optional[str] = Header(default=None, alias="X-WOPI-Lock"),
    x_wopi_item_version: Optional[str] = Header(default=None, alias="X-WOPI-ItemVersion"),
) -> Response:
    """Persist new docx bytes for the workspace.

    Spec contract:
      - 200 on success, with ``X-WOPI-ItemVersion`` set to the new
        version string.
      - 409 with ``X-WOPI-Lock: <current>`` if our lock state doesn't
        match the client's claim.
      - 401 on bad token, 404 on unknown file, 413 on oversized body.

    Implementation order (atomicity carefully):
      1. Verify access token (workspace must match).
      2. Verify the workspace is editable for this token (mode=write).
      3. Verify the lock token, if a lock is held.
      4. Read request body; bound the size.
      5. Mint a new asset_versions UUID up front.
      6. Write bytes to object storage at the new version's key.
      7. Insert asset_versions row + update workspace columns in one
         transaction. If the DB write fails the storage object is
         stranded but referenced from nowhere — a periodic cleanup
         job sweeps unreferenced versioned blobs.
      8. Return 200 with the new ItemVersion in the response header.
    """
    claims = _authorize(file_id, access_token)
    if claims.mode != "write":
        # Read-only token can't save. WOPI treats this as 404 per the
        # spec's "PutFile when UserCanWrite is false" guidance; some
        # implementations use 403. We pick 404 to match the spec's
        # explicit example.
        raise HTTPException(status_code=404, detail="read-only session cannot save")

    # ----- 3. Lock check -----
    # If a lock is held on the file, the PutFile's X-WOPI-Lock must
    # match it. WOPI's "unlocked save" case (no lock held, no header
    # sent) is also allowed; we accept it but return 409 if the client
    # claims a lock that nobody holds.
    with selected_branch_scope(claims.project_branch_id):
        current_lock = await get_lock(file_id=str(file_id))
    if current_lock is not None:
        if not x_wopi_lock or x_wopi_lock != current_lock.token:
            return Response(
                status_code=409,
                headers={"X-WOPI-Lock": current_lock.token},
            )
    elif x_wopi_lock:
        # Client thinks it has a lock; we say it doesn't. 409 with
        # empty X-WOPI-Lock — client will resync.
        return Response(status_code=409, headers={"X-WOPI-Lock": ""})

    # ----- 4. Read body, bound size -----
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="empty body")
    if len(body) > _MAX_DOCX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"docx exceeds {_MAX_DOCX_BYTES} bytes",
        )

    # ----- 5. ItemVersion concurrency + persist via shared helper.
    # Open the transaction first so we can reject a stale ItemVersion
    # BEFORE touching object storage. ``persist_new_docx_revision``
    # writes the blob and stitches the asset_versions row in one unit;
    # the helper is shared with the agent's UNO write path so both
    # save shapes stay coherent. ---
    with wopi_session(claims) as session:
        workspace = _load_workspace(session, file_id, claims)
        if x_wopi_item_version is not None and workspace.blob_etag is not None:
            if x_wopi_item_version != workspace.blob_etag:
                logger.warning(
                    "WOPI PutFile rejected workspace=%s due to ItemVersion mismatch "
                    "(client=%s server=%s)",
                    file_id,
                    x_wopi_item_version,
                    workspace.blob_etag,
                )
                return Response(
                    status_code=409,
                    headers={
                        "X-WOPI-ItemVersion": workspace.blob_etag,
                        "X-WOPI-Lock": (current_lock.token if current_lock else ""),
                    },
                )
        try:
            revision = persist_new_docx_revision(
                session,
                workspace,
                new_bytes=body,
                label="wopi save",
                actor_id=claims.user_id,
            )
        except MalwareScanError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("WOPI PutFile failed for workspace %s", file_id)
            raise HTTPException(status_code=500, detail="failed to persist docx blob") from exc
        session.commit()
        # Inside a branch the save landed on a working copy with its own id;
        # the re-extract has to name that row or it re-reads the Main blob.
        saved_workspace_id = revision.workspace.id

    # Kick the reextract worker so the cached materialized_text (read
    # by the agent's read_text + the search-indexing pipeline) catches
    # up with the docx the user just saved. enqueue_reextract never
    # raises — a broken Redis can't block the save response.
    from backend.modules.document_workspaces.reextract import enqueue_reextract

    enqueue_reextract(saved_workspace_id, project_branch_id=claims.project_branch_id)

    return Response(
        status_code=200,
        headers={"X-WOPI-ItemVersion": str(revision.blob_etag)},
    )


# ---------------------------------------------------------------------------
# Lock / Unlock / RefreshLock / GetLock — dispatched by X-WOPI-Override.
# ---------------------------------------------------------------------------


@router.post("/files/{file_id}")
async def lock_operations(
    file_id: uuid.UUID,
    access_token: Optional[str] = Query(default=None),
    x_wopi_override: Optional[str] = Header(default=None, alias="X-WOPI-Override"),
    x_wopi_lock: Optional[str] = Header(default=None, alias="X-WOPI-Lock"),
) -> Response:
    """Single endpoint that dispatches LOCK / UNLOCK / REFRESH_LOCK /
    GET_LOCK based on the ``X-WOPI-Override`` header. Mirrors the WOPI
    spec's single-URL-multiple-verb shape so clients (Collabora) can
    pipeline these without separate route resolution."""
    claims = _authorize(file_id, access_token)
    with selected_branch_scope(claims.project_branch_id):
        return await _lock_operations_scoped(
            file_id=file_id,
            claims=claims,
            x_wopi_override=x_wopi_override,
            x_wopi_lock=x_wopi_lock,
        )


async def _lock_operations_scoped(
    *,
    file_id: uuid.UUID,
    claims: WopiSessionClaims,
    x_wopi_override: Optional[str],
    x_wopi_lock: Optional[str],
) -> Response:
    """Dispatch a lock operation inside the token's signed branch scope."""

    op = (x_wopi_override or "").upper()

    # Existence + read-vs-write gating. Loads the workspace to confirm
    # it still exists (a stale token for a since-deleted workspace 404s
    # here rather than reaching the lock store) but doesn't read any
    # column off the row — the lock cycle is keyed on file_id only.
    with wopi_session(claims) as session:
        _load_workspace(session, file_id, claims)
    if claims.mode != "write" and op in ("LOCK", "UNLOCK", "REFRESH_LOCK"):
        raise HTTPException(status_code=404, detail="read-only session cannot modify lock")

    file_id_str = str(file_id)

    if op == "LOCK":
        if not x_wopi_lock:
            raise HTTPException(status_code=400, detail="X-WOPI-Lock required for LOCK")
        try:
            await acquire_lock(file_id=file_id_str, lock_token=x_wopi_lock)
            return Response(status_code=200)
        except LockConflict as exc:
            return Response(
                status_code=409,
                headers={"X-WOPI-Lock": exc.current_token},
            )

    if op == "UNLOCK":
        if not x_wopi_lock:
            raise HTTPException(status_code=400, detail="X-WOPI-Lock required for UNLOCK")
        try:
            await release_lock(file_id=file_id_str, lock_token=x_wopi_lock)
            return Response(status_code=200)
        except LockConflict as exc:
            return Response(
                status_code=409,
                headers={"X-WOPI-Lock": exc.current_token},
            )

    if op == "REFRESH_LOCK":
        if not x_wopi_lock:
            raise HTTPException(status_code=400, detail="X-WOPI-Lock required for REFRESH_LOCK")
        try:
            await refresh_lock(file_id=file_id_str, lock_token=x_wopi_lock)
            return Response(status_code=200)
        except LockConflict as exc:
            return Response(
                status_code=409,
                headers={"X-WOPI-Lock": exc.current_token},
            )

    if op == "GET_LOCK":
        current = await get_lock(file_id=file_id_str)
        return Response(
            status_code=200,
            headers={"X-WOPI-Lock": current.token if current else ""},
        )

    if op in ("PUT_RELATIVE", "RENAME_FILE"):
        # We advertise UserCanNotWriteRelative=true / UserCanRename=false
        # in CheckFileInfo, so a well-behaved client never invokes
        # these. Defended explicitly to keep accidental requests safe.
        return Response(status_code=501)

    # Unknown / missing override.
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"unsupported or missing X-WOPI-Override: {x_wopi_override!r}",
    )
