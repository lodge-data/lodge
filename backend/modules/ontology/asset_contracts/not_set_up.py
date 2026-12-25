"""Tell an asset nobody has set up for the Data Map apart from a broken one."""

from __future__ import annotations

from collections.abc import Iterable

#: The one contract gap that means "nobody has put this table on the Data Map
#: yet" rather than "its mapping is broken". Pipelines report it as a note.
UNMAPPED_TABLE_REASON = (
    "No active tabular ontology mapping or row-agent projection is configured for this DataTable."
)

#: The one document contract gap that means "nobody has set this document up
#: for the Data Map yet" rather than "its setup is wrong". Pipelines report it as
#: a note.
UNCONFIGURED_DOCUMENT_REASON = (
    "Configure an extraction contract for this document before running extraction."
)

_NOT_SET_UP_REASONS = {
    "datatable": UNMAPPED_TABLE_REASON,
    "document": UNCONFIGURED_DOCUMENT_REASON,
}


def is_not_set_up(source_asset_kind: str | None, blockers: Iterable[str] | None) -> bool:
    """True when a contract's only blocker is that its source was never set up.

    A synced table with no mapping, or a document with no extraction contract,
    is the normal state of new data, not a failure anyone has to act on.
    """
    reason = _NOT_SET_UP_REASONS.get(str(source_asset_kind or ""))
    return reason is not None and set(blockers or ()) == {reason}
