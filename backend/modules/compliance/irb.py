"""IRB / ethics metadata service + protocol-active gate.

Thin layer over ``Project.irb_metadata``. Read side runs every
@field_validator so hand-edited rows fail loudly. Write side
stages the row update; the caller owns the transaction.

``assert_protocol_active`` is the compliance gate that endpoints
call BEFORE serving regulated data (e.g., workspace
documents with consent-based access). Missing IRB metadata is
treated as **unregulated** — the gate passes. Operators that
want stricter "no metadata = blocked" semantics wrap this with
their own check at the endpoint layer.

Error messages intentionally omit the project_id so that
IrbMetadataError strings (which may surface in HTTP responses
via generic exception handlers) cannot be used as an enumeration
oracle. The id is still available to callers via logging at the
raise site if they want it in server logs.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Optional

from sqlmodel import Session

from backend.models.projects.projects import IrbMetadata, Project

logger = logging.getLogger(__name__)


class IrbMetadataError(Exception):
    """Raised when the project isn't found or the protocol-active
    check fails. Separate type from ``CitationMetadataError`` so
    callers can target compliance errors specifically."""


def get_irb_metadata(session: Session, project_id: uuid.UUID) -> Optional[IrbMetadata]:
    """Return the validated IRB metadata, or ``None`` when the
    project row has no metadata yet. Raises
    :class:`IrbMetadataError` on missing project."""
    project = session.get(Project, project_id)
    if project is None:
        logger.info("IRB metadata lookup: project %s not found", project_id)
        raise IrbMetadataError("Project not found")
    if project.irb_metadata is None:
        return None
    # Re-run validators on read — schema drift caught here, not
    # later at gate-check time.
    return IrbMetadata.model_validate(project.irb_metadata)


def set_irb_metadata(
    session: Session,
    project_id: uuid.UUID,
    metadata: IrbMetadata,
) -> IrbMetadata:
    """Replace the project's IRB metadata. Caller owns tx."""
    project = session.get(Project, project_id)
    if project is None:
        logger.info("IRB metadata write: project %s not found", project_id)
        raise IrbMetadataError("Project not found")
    # exclude_none keeps the stored document tight — unset fields
    # stay absent rather than stored as explicit nulls, so
    # operators inspecting the JSONB can distinguish "not set"
    # from "deliberately cleared".
    project.irb_metadata = metadata.model_dump(mode="json", exclude_none=True)
    session.add(project)
    return metadata


def assert_protocol_active(
    session: Session,
    project_id: uuid.UUID,
    *,
    today: Optional[date] = None,
) -> None:
    """Raise :class:`IrbMetadataError` if the project's IRB
    protocol is lapsed or pending. Missing metadata passes —
    the project is considered unregulated.

    Fail-closed on missing expiration_date: an IRB protocol
    without a stated expiration is treated as not-yet-renewed,
    not as open-ended approval (45 CFR §46.109(e) continuing
    review requirement).

    Endpoints wrap this before serving regulated data. The
    error message carries the specific reason (expired /
    pending / no approval date / no expiration date) so the UI
    can show an actionable message rather than a generic 403."""
    metadata = get_irb_metadata(session, project_id)
    if metadata is None:
        return  # unregulated
    if metadata.approval_date is None:
        logger.info("IRB gate: project %s blocked — no approval date", project_id)
        raise IrbMetadataError("IRB protocol has no approval date")
    if metadata.expiration_date is None:
        logger.info("IRB gate: project %s blocked — no expiration date", project_id)
        raise IrbMetadataError("IRB protocol has no expiration date")
    check_day = today if today is not None else date.today()
    if metadata.approval_date > check_day:
        logger.info(
            "IRB gate: project %s blocked — approval date %s is in the future",
            project_id,
            metadata.approval_date,
        )
        raise IrbMetadataError(
            f"IRB protocol not yet active (approval date {metadata.approval_date.isoformat()})"
        )
    if metadata.expiration_date <= check_day:
        logger.info(
            "IRB gate: project %s blocked — expired on %s",
            project_id,
            metadata.expiration_date,
        )
        raise IrbMetadataError(f"IRB protocol expired on {metadata.expiration_date.isoformat()}")


__all__ = [
    "IrbMetadataError",
    "assert_protocol_active",
    "get_irb_metadata",
    "set_irb_metadata",
]
