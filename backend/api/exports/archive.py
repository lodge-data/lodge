"""Archival-bundle export endpoints.

Route:

- ``GET /projects/{project_id}/archive/bagit`` — download a
  BagIt (RFC 8493) ZIP containing the project's metadata,
  publications, reports, and DMP. Gated by
  :func:`verify_project_access`.

BagIt is the archival format institutional repositories (ICPSR,
Dataverse, Library of Congress crawlers) accept for long-term
preservation deposit. The generated bag validates against the
python-bagit CLI's checks (manifest-sha256 + tagmanifest-sha256)
and unzips to a directory tree a human can inspect.
"""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.modules.archive import build_bagit_zip, gather_project_bag

router = APIRouter(prefix="/projects/{project_id}/archive", tags=["archive"])

# Same filename-sanitizing pattern as every other export endpoint:
# strips spaces/quotes/CRLF so the Content-Disposition header can
# never be hijacked by a crafted project name.
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(stem: str, extension: str) -> str:
    scrubbed = _FILENAME_SAFE_RE.sub("_", stem).strip("._-") or "bag"
    return f"{scrubbed[:100]}.{extension}"


@router.get("/bagit")
def export_project_bagit(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Download a BagIt ZIP of the project's archival payload."""
    # Gather inside the session, then close it before serializing
    # the (potentially large) bundle to bytes.
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            bundle = gather_project_bag(session, project_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    # Serialize outside the session (pure transform).
    content = build_bagit_zip(bundle)
    filename = _safe_filename(f"lodge_bag_{bundle.slug}", "zip")
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


__all__ = ["router"]
