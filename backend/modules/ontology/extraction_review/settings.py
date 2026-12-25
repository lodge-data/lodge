"""The project-level switch that holds document extraction for review."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from backend.models.projects.projects import Project

ExtractionReviewMode = Literal["off", "hold"]

#: Extraction writes straight into the graph.
EXTRACTION_REVIEW_MODE_OFF: ExtractionReviewMode = "off"
#: Extraction is stored as a pending review; nothing reaches the graph until
#: a reviewer accepts it.
EXTRACTION_REVIEW_MODE_HOLD: ExtractionReviewMode = "hold"
EXTRACTION_REVIEW_MODES: tuple[ExtractionReviewMode, ...] = (
    EXTRACTION_REVIEW_MODE_OFF,
    EXTRACTION_REVIEW_MODE_HOLD,
)


def project_extraction_review_mode(session: Any, project_id: uuid.UUID) -> ExtractionReviewMode:
    """The project's review mode; a missing project or unknown value is ``off``.

    ``off`` is the safe reading of an unknown value because it is the behavior
    every project had before the setting existed; the API only ever stores one
    of ``EXTRACTION_REVIEW_MODES``."""

    project = session.get(Project, project_id)
    if project is None:
        return EXTRACTION_REVIEW_MODE_OFF
    if project.extraction_review_mode == EXTRACTION_REVIEW_MODE_HOLD:
        return EXTRACTION_REVIEW_MODE_HOLD
    return EXTRACTION_REVIEW_MODE_OFF


__all__ = [
    "EXTRACTION_REVIEW_MODES",
    "EXTRACTION_REVIEW_MODE_HOLD",
    "EXTRACTION_REVIEW_MODE_OFF",
    "ExtractionReviewMode",
    "project_extraction_review_mode",
]
