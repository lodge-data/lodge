"""Choose a safe starting chunk when a facet scan resumes."""

from backend.models.knowledge.ontology_property_facet_summary import OntologyPropertyFacetSummary

_RESUME_ROWS = 50


def initial_chunk_rows(row: OntologyPropertyFacetSummary | None, maximum: int) -> int:
    """Retry incomplete or interrupted scans small, then let successful chunks grow."""
    if row is not None and (
        row.progress_cursor is not None
        or row.staging_count is not None
        or row.accumulating_generation is not None
    ):
        return min(maximum, _RESUME_ROWS)
    return maximum
