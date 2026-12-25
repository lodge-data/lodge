"""Bounded property-spelling suggestions for the Ontology Studio agent."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.property_values.merge import merge_proposal_preview
from backend.modules.ontology.property_values.merge_proposal_cache import (
    MergeProposalsPending,
    MergeProposalsTimedOut,
    merge_proposals,
)
from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access

from .shared import _page_rows


class PropertyMergeQueryMixin:
    _session_factory: Any
    _require_read_access: Any

    def _list_property_merge_proposals(self, *, offset: int, limit: int) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_read_access(session)
            # Suggestions quote many records, including protected spellings.
            # The agent operation must admit every record before using a cache.
            if not unrestricted_project_access(session, project.id):
                return {
                    "error": (
                        "Property merge proposals are available only to people who can read "
                        "every record in this project."
                    )
                }
            preview = merge_proposal_preview(project.id)
            try:
                rows = merge_proposals(session, project)
            except MergeProposalsPending as pending:
                return {
                    "status": "pending",
                    "message": str(pending),
                    "retry_after_seconds": pending.retry_after,
                    "preview": preview,
                }
            except MergeProposalsTimedOut as timed_out:
                return {"status": "timed_out", "error": str(timed_out), "preview": preview}
            return {**_page_rows(rows, offset=offset, limit=limit), "preview": preview}
