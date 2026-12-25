"""Citation metadata read/write helpers.

Thin layer over the ``PublishedDataset.citation_metadata`` JSONB
column. Reads validate the stored blob through
:class:`CitationMetadata` so hand-edited or schema-drifted JSON
surfaces as a ValidationError rather than silently mismatching
downstream consumers. Writes dump via ``model_dump(mode="json")``
to ensure nested structures serialize deterministically (sorted
keys would be even better for cache-friendliness but
``model_dump`` already emits in field-declaration order).

Scope: pure CRUD + validation. Citation-string formatting
(APA/BibTeX/RIS) and DOI minting are handled by separate modules.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.publishing import CitationMetadata, PublishedDataset
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy


class CitationMetadataError(Exception):
    """Raised when the publication row isn't found or the stored
    JSON fails validation on read."""


def get_citation_metadata(
    session: Session, publication_id: uuid.UUID
) -> Optional[CitationMetadata]:
    """Return the validated citation metadata, or ``None`` when
    the row has no metadata yet. Raises
    :class:`CitationMetadataError` when the publication itself
    is missing (distinguishes from "publication exists, no
    citation yet")."""
    # A branch that already edited this publication owns a working copy under
    # a different physical id while callers still pass the logical (Main) id,
    # so a plain get would read Main's stale metadata back over that edit.
    pub = visible_scoped_row_or_none(session, PublishedDataset, publication_id)
    if pub is None:
        raise CitationMetadataError(f"Publication {publication_id} not found")
    if pub.citation_metadata is None:
        return None
    # ``model_validate`` re-runs every @field_validator on read so
    # drift-safe decoding — a hand-edited JSONB with a bogus DOI
    # fails at read, not silently at the 11.3 DataCite submission.
    return CitationMetadata.model_validate(pub.citation_metadata)


def set_citation_metadata(
    session: Session,
    publication_id: uuid.UUID,
    metadata: CitationMetadata,
) -> CitationMetadata:
    """Replace the publication's citation metadata. Validator-
    driven — callers that already built a ``CitationMetadata``
    pass it through; the service dumps to JSON-friendly dict for
    storage. Commits the caller's transaction is the caller's
    responsibility; this helper only stages the row update.

    Returns the stored metadata (same instance, for call-chain
    ergonomics)."""
    pub = visible_scoped_row_or_none(session, PublishedDataset, publication_id)
    if pub is None:
        raise CitationMetadataError(f"Publication {publication_id} not found")
    # Writing citation metadata onto a publication still inherited from Main
    # is rejected at flush while a branch is checked out. Fork it first so the
    # edit lands on a branch-owned copy that merge can promote.
    pub = ensure_working_copy(
        session,
        pub,
        resource_kind=AssetKind.PUBLISHED_DATASET.value,
        display_name=pub.label,
    )
    pub.citation_metadata = metadata.model_dump(mode="json", exclude_none=False)
    session.add(pub)
    return metadata


__all__ = [
    "CitationMetadataError",
    "get_citation_metadata",
    "set_citation_metadata",
]
