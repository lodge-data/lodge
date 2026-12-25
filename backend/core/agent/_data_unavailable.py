"""Turn a data-availability read failure into an explicit no-fabrication
directive for the agent.

When a project table's rows are genuinely unavailable (a dropped live table
with no parquet archive, a missing snapshot blob), the agent must not paper
over the gap with invented "test" values and then declare the deliverable
complete — which is exactly what produced a fabricated audit report. These
failures are data problems, not query bugs, so the agent's correct move is
to find the real data elsewhere or mark the goal blocked.

Detection is by exception type, not message text: the storage layer already
raises typed errors for exactly this distinction, and substring matching
would silently decay the moment a message constant is reworded.
"""

from __future__ import annotations

_DIRECTIVE = (
    " This is a DATA AVAILABILITY failure, not a query syntax problem: the "
    "underlying rows are missing. Do NOT fabricate, invent, or substitute "
    "placeholder/test values to fill the deliverable. Get the real data "
    "another way if a source exists; otherwise call update_goal with "
    "status=blocked naming this exact data gap, and do not deliver a document "
    "populated with invented data."
)


def _availability_error_types() -> tuple[type[BaseException], ...]:
    # Imported lazily: this module sits in the agent layer and must not pull
    # the table-storage stack into every agent import path.
    from backend.core.tables.duckdb.types import BlobUnavailableError
    from backend.core.tables.storage.tiered_read import TieredReadError

    return (TieredReadError, BlobUnavailableError)


def augment_data_error(message: str, exc: BaseException | None = None) -> str:
    """Append the no-fabrication directive when ``exc`` is a data-availability
    failure; otherwise return ``message`` unchanged.

    ``exc`` may also be a wrapper whose ``__cause__`` chain contains the
    availability error (DuckDB wraps the blob loader's failure).
    """
    availability_types = _availability_error_types()
    current = exc
    while current is not None:
        if isinstance(current, availability_types):
            return message + _DIRECTIVE
        current = current.__cause__
    return message


__all__ = ["augment_data_error"]
