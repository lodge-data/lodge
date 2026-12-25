"""DMP (Data Management Plan) generation endpoints.

Two agencies exposed; both share the gather + render-outside-session
pattern. Adding another grant template is a new route that passes its
renderer + title stem into ``_export_dmp``.

Routes:

- ``GET /projects/{project_id}/dmp/nsf?format=md|pdf|docx`` — NSF DMP
  (PAPPG II.C.2.j five sections).
- ``GET /projects/{project_id}/dmp/nih?format=md|pdf|docx`` — NIH
  DMSP (NOT-OD-21-013 six elements, effective 2023-01-25).

Each endpoint is gated by :func:`verify_project_access` — DMPs
expose IRB metadata + asset counts which are project-scoped.
"""

from __future__ import annotations

import re
import uuid
from typing import Callable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.documents.reports import Report
from backend.modules.dmp import (
    DmpContext,
    gather_dmp_context,
    render_nih_dmsp_markdown,
    render_nsf_dmp_markdown,
)
from backend.modules.reports import render_docx, render_pdf

router = APIRouter(prefix="/projects/{project_id}/dmp", tags=["dmp"])

DmpFormat = Literal["md", "pdf", "docx"]

_CONTENT_TYPES: dict[str, str] = {
    "md": "text/markdown; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Same scrubber pattern as the report-export endpoint — keeps the
# Content-Disposition filename safe across browsers + OSes (no spaces,
# no quotes, no CR/LF for header injection).
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_filename(stem: str, extension: str) -> str:
    scrubbed = _FILENAME_SAFE_RE.sub("_", stem).strip("._-") or "dmp"
    return f"{scrubbed[:100]}.{extension}"


def _empty_lookup(_kind: str, _asset_id: str) -> Optional[str]:
    """The DMP body is self-contained — it doesn't carry asset_refs
    that need name resolution. Returning None for every probe keeps
    the renderer's contract honored."""
    return None


def _export_dmp(
    project_id: uuid.UUID,
    user: AuthUser,
    export_format: DmpFormat,
    renderer: Callable[[DmpContext], str],
    filename_prefix: str,
    wrapper_title_prefix: str,
) -> Response:
    """Render a DMP for the given project in the requested format.

    The caller supplies the renderer + filename prefix; everything
    else — access gate, gather step, session-close-before-render,
    PDF/DOCX in-memory Report wrapper, filename sanitizing — is
    shared between agencies.
    """
    # Read project state inside the session.
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            ctx = gather_dmp_context(session, project_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    # Render *outside* the session. The PDF/DOCX path
    # constructs an in-memory Report (a SQLModel(table=True)
    # class); doing that while the session is still open could let
    # SQLAlchemy's identity-map machinery treat the wrapper as
    # session-attached on a future code path. Closing the session
    # first decouples rendering from persistence entirely.
    markdown = renderer(ctx)
    if export_format == "md":
        content: bytes = markdown.encode("utf-8")
    else:
        wrapper = Report(
            id=uuid.uuid4(),
            project_id=project_id,
            title=f"{wrapper_title_prefix} — {ctx.project_name}",
            body_markdown=markdown,
            asset_refs=[],
        )
        if export_format == "pdf":
            content = render_pdf(wrapper, _empty_lookup)
        else:
            content = render_docx(wrapper, _empty_lookup)

    filename = _safe_filename(f"{filename_prefix}_{ctx.project_name}", export_format)
    return Response(
        content=content,
        media_type=_CONTENT_TYPES[export_format],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/nsf")
def export_nsf_dmp(
    project_id: uuid.UUID,
    export_format: DmpFormat = Query(default="md", alias="format"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Generate the NSF DMP for the project in the requested format."""
    return _export_dmp(
        project_id=project_id,
        user=user,
        export_format=export_format,
        renderer=render_nsf_dmp_markdown,
        filename_prefix="NSF_DMP",
        wrapper_title_prefix="NSF DMP",
    )


@router.get("/nih")
def export_nih_dmsp(
    project_id: uuid.UUID,
    export_format: DmpFormat = Query(default="md", alias="format"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Generate the NIH DMSP (NOT-OD-21-013) for the project."""
    return _export_dmp(
        project_id=project_id,
        user=user,
        export_format=export_format,
        renderer=render_nih_dmsp_markdown,
        filename_prefix="NIH_DMSP",
        wrapper_title_prefix="NIH DMSP",
    )


__all__ = ["router"]
