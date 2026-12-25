"""Pure builder for the WOPI CheckFileInfo response payload.

CheckFileInfo is the first WOPI call Collabora makes after the
browser opens the iframe: it describes the file (name, size, version)
and the caller's capabilities (read-only? can lock? owner can kick
everyone out?). Collabora reads this once at session start and again
periodically to refresh.

Pulled out as a pure function so the WOPI route is just request
plumbing — and so unit tests can pin the contract without needing to
spin up FastAPI or a database. The route in
:mod:`backend.api.document_workspaces.wopi` calls this with workspace + claims + the
``X-WOPI-ItemVersion`` to use.

The spec is documented at
https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/online/discovery
and https://sdk.collaboraonline.com/docs/advanced_integration.html ;
the field set below is the minimum Collabora exercises.
"""

from __future__ import annotations

from typing import Any

from backend.core.wopi.tokens import WopiSessionClaims
from backend.models.documents.workspaces import DocumentWorkspace


def build_check_file_info(
    *,
    workspace: DocumentWorkspace,
    claims: WopiSessionClaims,
    post_message_origin: str,
    export_allowed: bool,
) -> dict[str, Any]:
    """Build the CheckFileInfo response dict for ``workspace``.

    ``post_message_origin`` is the public Lodge origin the iframe is
    being served from (e.g. ``https://lodge.example.com``); Collabora
    only honors ``postMessage`` from this origin, which is how the
    frontend bridge listens for save / load / token-refresh events.

    ``export_allowed`` is whether this user may export the workspace. When
    not, the editor's download, export and print paths are disabled and
    hidden: each hands the user a complete copy outside Lodge.
    """
    can_write = claims.mode == "write"
    # X-WOPI-ItemVersion: opaque-to-the-spec string the host bumps on
    # every content change. We store the producing ``asset_versions.id``
    # in ``blob_etag``; falling back to a stable "v0" while the
    # workspace has no blob yet keeps the iframe's optimistic-concurrency
    # state machine consistent (it asks for Version on CheckFileInfo,
    # then expects PutFile responses to bump it).
    version = workspace.blob_etag or "v0"
    # BaseFileName needs an extension Collabora recognizes so it picks
    # the right editor (Writer vs Calc vs Impress). Workspaces today
    # are always ``.docx``; ``format`` is the source of truth once
    # blobs land, but we accept None for the pre-migration window.
    fmt = workspace.format or "docx"
    # Strip first, fall back to "document" if empty. The order matters:
    # a whitespace-only name ("Untitled  ") would otherwise yield
    # ".docx" because the truthiness check passes before strip runs.
    clean_name = (workspace.name or "").strip() or "document"
    base_file_name = f"{clean_name}.{fmt}"
    return {
        "BaseFileName": base_file_name,
        "Size": int(workspace.size_bytes or 0),
        # OwnerId is opaque to the client but is part of CheckFileInfo's
        # required surface. We use the workspace creator's id so it
        # stays stable across editing sessions (some hosts use a per-
        # session id which makes Collabora's "owner kicked everyone"
        # affordance hard to reason about).
        "OwnerId": str(workspace.created_by) if workspace.created_by else str(workspace.id),
        "UserId": str(claims.user_id),
        "UserFriendlyName": claims.user_friendly_name or "Lodge user",
        # Caller's capabilities.
        "UserCanWrite": can_write,
        # Disable SaveAs — Lodge owns workspace creation. UserCan*Rename
        # mirrors: Collabora's "rename" affordance creates a new
        # workspace outside Lodge's project/role checks, which we
        # don't want.
        "UserCanNotWriteRelative": True,
        "UserCanRename": False,
        # Capability advertisement to the client. These are all
        # required for Collabora's normal edit + collab flow.
        "SupportsLocks": True,
        "SupportsGetLock": True,
        "SupportsUpdate": True,
        "SupportsRename": False,
        "SupportsDeleteFile": False,
        # Collabora uses extended (>1KB) lock tokens; without this the
        # client truncates the lock and PutFile's lock comparison
        # silently mismatches.
        "SupportsExtendedLockLength": True,
        # Owner termination = host can force-close everyone's session.
        # Used by the admin "kick from doc" flow; the
        # capability flag must be advertised for that to work.
        "EnableOwnerTermination": True,
        # PostMessageOrigin is required for the postMessage bridge the
        # frontend uses to listen for App_LoadingStatus / Action_Save_Resp
        # etc. Missing this disables the bridge silently.
        "PostMessageOrigin": post_message_origin,
        # Version string — see comment on `version` above.
        "Version": version,
        # Download-as, export-as-PDF and print each hand over a complete copy.
        "DisableExport": not export_allowed,
        "HideExportOption": not export_allowed,
        "DisablePrint": not export_allowed,
        "HidePrintOption": not export_allowed,
    }
