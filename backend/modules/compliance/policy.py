"""Public-release policy gate for capability URLs.

Lodge issues two kinds of capability URL:

- **Share links** (``exsh_*``) — single-recipient access to an
  asset, optional password, optional expiry, optional view cap.
- **Public embeds** (``exemb_*``) — iframe-friendly read access
  to a published dataset for citation pages.

Both grant access to *anyone holding the token*. By design they
have no authenticated user and no organisational scope. That
makes them incompatible with the two policy regimes that prohibit
unrestricted public release:

- **FERPA** — the project's ``ferpa_protected`` flag indicates the
  rows contain personally identifiable information from education
  records. FERPA permits intra-school access by officials with
  "legitimate educational interest" — but a capability URL has
  no recipient identity, so the disclosure is automatically
  out-of-school and out of compliance.
- **Export controls** (ITAR / EAR / other) — the project's
  ``export_controls.classification`` indicates the rows are
  restricted to US persons, project owners, or admins. A
  capability URL grants unrestricted distribution by definition.

This module provides a single gate, ``assert_asset_publicly_releasable``,
called BOTH at issue time (refuse to mint a token for a
restricted asset) and at redeem time (refuse to honour a token
issued before the flag was set — defense in depth).

Why both gates: a project can be classified or flagged AFTER a
share link or embed token was issued. Issue-time gating prevents
new tokens; redeem-time gating retroactively shields previously-
issued tokens. Either alone is insufficient.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from typing import Optional

from sqlmodel import Session, col, select

from backend.modules.assets.registry import model_for
from backend.modules.compliance.export_controls import (
    RESTRICTED_CLASSIFICATIONS,
    ExportControlsError,
    get_export_controls,
)

logger = logging.getLogger(__name__)


class PublicReleaseForbiddenError(Exception):
    """Raised when a capability URL would expose an asset whose
    project policy forbids unrestricted public release.

    Carries a stable ``reason`` code (``"ferpa_protected"`` or
    ``"export_controlled"``) the audit hook can record. The
    HTTP message is intentionally generic ("not found" /
    "asset not eligible for public release") so the gate isn't
    an oracle for the policy state.
    """

    def __init__(self, reason: str, message: Optional[str] = None) -> None:
        super().__init__(message or "asset not eligible for public release")
        self.reason = reason


def _resolve_project_id(
    session: Session, asset_kind: str, asset_id: uuid.UUID
) -> Optional[uuid.UUID]:
    """Look up the asset row's ``project_id``.

    Returns ``None`` if the asset has no project binding (e.g. a
    legacy row predating project scoping, where ``project_id`` is
    null on Document).
    Without a project there's no policy to consult, so an unbound
    asset is treated as eligible — operators on those legacy rows
    have nothing classified to lose.

    Returns ``None`` if the asset row is missing entirely. Caller
    decides how to handle that — issue-time logic raises
    ``InvalidShareLinkError`` for missing assets via a separate
    pre-check, redeem-time logic surfaces a 404.
    """
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        return None
    project_id = getattr(asset, "project_id", None)
    if not isinstance(project_id, uuid.UUID):
        return None
    return project_id


def assert_asset_publicly_releasable(
    session: Session, asset_kind: str, asset_id: uuid.UUID
) -> None:
    """Raise :class:`PublicReleaseForbiddenError` if the asset's
    project is FERPA-protected OR has any restricted export-control
    classification.

    Capability URLs (share links, public embeds) call this BOTH at
    issue and at redeem so a flag flipped after issuance still
    shields the asset.

    No project binding → pass. No project flag set → pass. The
    function is read-only and does NOT mint audit events; callers
    own their own audit emission so the same gate can plug into
    issue-time (no audit context) and redeem-time (rich audit
    context with token prefix + IP) without coupling.
    """
    project_id = _resolve_project_id(session, asset_kind, asset_id)
    if project_id is None:
        return
    assert_project_publicly_releasable(session, project_id)


def assert_project_publicly_releasable(session: Session, project_id: uuid.UUID) -> None:
    """Raise :class:`PublicReleaseForbiddenError` if the project is FERPA-protected
    or carries a restricted export-control classification.

    The project-level form of :func:`assert_asset_publicly_releasable`, for a
    public read that names the project rather than one asset (a published app).
    """
    # Lazy import — avoids a circular pull through Project, which
    # imports through models that themselves import policy helpers
    # in the asset registry path.
    from backend.modules.compliance.ferpa import is_ferpa_protected

    if is_ferpa_protected(session, project_id):
        raise PublicReleaseForbiddenError(
            "ferpa_protected",
            "asset's project is FERPA-protected; capability URLs are "
            "not permitted for FERPA-flagged data",
        )

    try:
        metadata = get_export_controls(session, project_id)
    except ExportControlsError:
        # Project missing during the read — treat as unrestricted
        # (the share/redeem path will surface its own 404 on the
        # missing project; we don't want to convert "missing" into
        # "policy violation").
        return
    if metadata is not None and metadata.classification in RESTRICTED_CLASSIFICATIONS:
        raise PublicReleaseForbiddenError(
            "export_controlled",
            "asset's project carries restricted export-control "
            "classification; capability URLs are not permitted",
        )


def publicly_releasable_projects(
    session: Session, project_ids: Iterable[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """The projects among ``project_ids`` that may be released publicly, from one query.

    The batch form of :func:`assert_project_publicly_releasable`, for a request
    that must check several projects (a published app's source projects, on every
    request). It loads the rows once and applies the single-project rule to each,
    which then finds the row already loaded, so the two cannot disagree. Nothing
    is remembered between calls: a project flagged a moment ago is refused now.
    """
    # Lazy import, as in assert_project_publicly_releasable.
    from backend.models.projects.projects import Project

    wanted = set(project_ids)
    if not wanted:
        return frozenset()
    # One round trip puts every row in the session, where the per-project rule reads it.
    list(session.scalars(select(Project).where(col(Project.id).in_(wanted))))
    releasable = set()
    for project_id in wanted:
        try:
            assert_project_publicly_releasable(session, project_id)
        except PublicReleaseForbiddenError:
            continue
        releasable.add(project_id)
    return frozenset(releasable)


__all__ = [
    "PublicReleaseForbiddenError",
    "assert_asset_publicly_releasable",
    "assert_project_publicly_releasable",
    "publicly_releasable_projects",
]
