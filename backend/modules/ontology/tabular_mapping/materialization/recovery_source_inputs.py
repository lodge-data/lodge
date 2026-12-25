"""Lock the immutable input contract for independent unfiltered-source recovery."""

from backend.core.ontology.branch_visibility import owner_of
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import require_scope


def require_source_recovery_inputs(session, *, mapping, table, pins, check_cancel):
    """Reject changed inputs and return the logical owner while read locks remain."""
    check_cancel()
    session.refresh(mapping, with_for_update={"read": True})
    session.refresh(table, with_for_update={"read": True})
    require_scope(mapping, table)
    config = mapping.mapping_config or {}
    owner = owner_of(mapping, session=session)
    if (
        table.live_transaction_id is None
        or owner_of(table, session=session) != owner
        or config.get("aggregation") != "time_series"
        or config.get("row_filter")
        or pins.get("source_transaction_id") != str(table.live_transaction_id)
        or pins.get("mapping_fingerprint") != mapping_content_fingerprint(mapping)
        or pins.get("schema_fingerprint") != mapping.schema_fingerprint
    ):
        raise ValueError("Source recovery inputs differ from pinned evidence")
    return owner
