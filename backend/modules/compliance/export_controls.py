"""Export-controls classification + access gate.

ITAR (International Traffic in Arms Regulations, 22 CFR 120-130)
and EAR (Export Administration Regulations, 15 CFR 730-774) are
US export-control regimes. When a research project holds data
subject to either, access must be restricted to **US persons** —
US citizens, permanent residents, or specific protected classes.
Non-US-person access is an export violation with civil penalties
up to $300k per violation + criminal penalties.

Design:

- **Classification is opt-in.** Projects with no
  ``export_controls`` metadata are treated as unrestricted (same
  backwards-compat pattern as IRB metadata).
  Only projects the admin explicitly classifies as ``ITAR`` or
  ``EAR`` trip the gate.

- **"US person" is a caller-certified boolean.** ``User.us_person_certified``
  defaults to ``False``. Operators flip the flag after reviewing
  the user's documentation out-of-band (passport, green card,
  I-9). The code does not try to be a legal compliance officer
  — we enforce the boolean the operator set.

- **Admins + project owners bypass the gate.** Admin users are
  assumed to have cleared the certification in operator-manual
  onboarding (they have full-deployment access anyway). Project
  owners bypass because they're the ones classifying the
  project — if they can't read it, who can?

- **Fail closed.** Missing ``us_person_certified`` (old rows
  without the column on SQLite paths) is treated as False. A
  classified project with an unclassified caller → 403.

- **Error messages avoid leaking classification.** We return the
  same 403 whether the project is ITAR or EAR — the distinction
  is a compliance detail the caller doesn't need, and leaking it
  would make the gate a classification-enumeration oracle for
  accounts that shouldn't have access.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)


# Strings we accept as classification values. Plan text says
# "ITAR/EAR flags" plus an escape hatch for other regimes (e.g.,
# NNPI, dual-use technology). ``none`` is reserved for operators
# who want to explicitly record "reviewed, not export-controlled"
# rather than leaving the column null (which is the
# not-yet-reviewed state).
ExportClassification = Literal["none", "ITAR", "EAR", "other"]

# Public so the `policy.py` capability-URL gate can import the
# same source of truth — adding a new regime here (e.g. NNPI) must
# automatically widen every gate, not let one silently miss the new
# value.
RESTRICTED_CLASSIFICATIONS = frozenset({"ITAR", "EAR", "other"})
_RESTRICTED_CLASSIFICATIONS = RESTRICTED_CLASSIFICATIONS


class ExportControlsError(Exception):
    """Raised when a non-US-person caller tries to access a
    classified project, or when the stored metadata is malformed."""


class ExportControls(BaseModel):
    """Validated shape of ``Project.export_controls``."""

    classification: ExportClassification
    # Optional free-form justification / category. Not consumed by
    # the gate — for operator record-keeping only.
    justification: Optional[str] = Field(default=None, max_length=2048)
    # Who classified it and when. Populated by the admin endpoint
    # at set time; treated as advisory by readers.
    declared_by: Optional[uuid.UUID] = None
    declared_at: Optional[datetime] = None


def get_export_controls(session: Session, project_id: uuid.UUID) -> Optional[ExportControls]:
    """Return the validated export-controls metadata, or ``None``
    when the project row has none yet. Raises
    :class:`ExportControlsError` on missing project."""
    project = session.get(Project, project_id)
    if project is None:
        logger.info("Export controls lookup: project %s not found", project_id)
        raise ExportControlsError("Project not found")
    if project.export_controls is None:
        return None
    # Re-run validators on read — schema drift on hand-edited rows
    # fails loudly here, not later at gate-check time.
    return ExportControls.model_validate(project.export_controls)


def set_export_controls(
    session: Session,
    project_id: uuid.UUID,
    metadata: ExportControls,
) -> ExportControls:
    """Replace the project's classification. Caller owns tx.

    ``None`` is accepted as a classification-clear path only via a
    dedicated ``delete`` endpoint; this setter requires a value.
    """
    project = session.get(Project, project_id)
    if project is None:
        raise ExportControlsError("Project not found")
    project.export_controls = metadata.model_dump(mode="json", exclude_none=True)
    session.add(project)
    return metadata


def clear_export_controls(session: Session, project_id: uuid.UUID) -> None:
    """Remove export-controls metadata — returns the project to
    the unclassified default."""
    project = session.get(Project, project_id)
    if project is None:
        raise ExportControlsError("Project not found")
    project.export_controls = None
    session.add(project)


def assert_export_controls_cleared(
    session: Session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    """Raise :class:`ExportControlsError` if the caller isn't
    cleared to see classified data in this project.

    No classification → pass (unrestricted). Classification of
    ``none`` (operator-reviewed, not restricted) → pass. ITAR / EAR
    / other → caller must be admin, project owner, OR
    ``us_person_certified=True``.

    Returning the same error string regardless of classification
    is intentional — the gate isn't a classification-enumeration
    oracle. Operators reading the audit log still see the
    classification on the project row itself.
    """
    try:
        metadata = get_export_controls(session, project_id)
    except ExportControlsError:
        raise
    if metadata is None or metadata.classification not in _RESTRICTED_CLASSIFICATIONS:
        return  # unrestricted

    project = session.get(Project, project_id)
    # ``get_export_controls`` already raised on missing project,
    # but belt-and-suspenders so a race between the two lookups
    # can't produce a confusing error.
    if project is None:
        raise ExportControlsError("Project not found")

    # Project owner bypass: owners are the operator-of-record for
    # their project and can always see their own classified data.
    if project.owner_id == user_id:
        return

    user = session.get(User, user_id)
    if user is None:
        raise ExportControlsError("Access denied by export controls")
    if user.is_admin:
        return
    if getattr(user, "us_person_certified", False):
        return

    logger.info(
        "Export controls gate: project %s blocked for user %s (classification hidden)",
        project_id,
        user_id,
    )
    raise ExportControlsError("Access denied by export controls")


__all__ = [
    "RESTRICTED_CLASSIFICATIONS",
    "ExportClassification",
    "ExportControls",
    "ExportControlsError",
    "assert_export_controls_cleared",
    "clear_export_controls",
    "get_export_controls",
    "set_export_controls",
]
