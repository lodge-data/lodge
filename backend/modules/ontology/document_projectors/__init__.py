"""Document ontology projector package."""

from __future__ import annotations

from backend.modules.ontology.document_projectors.legacy_review_repair import (
    LEGACY_DOCUMENT_REVIEW_FAILURE,
    legacy_document_review_projection_repair_plan,
    repair_legacy_document_review_projection_blocks,
)

__all__ = [
    "LEGACY_DOCUMENT_REVIEW_FAILURE",
    "legacy_document_review_projection_repair_plan",
    "repair_legacy_document_review_projection_blocks",
]
