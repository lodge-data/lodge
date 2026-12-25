"""Shared constants and small predicates for agent-task output discovery."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from backend.core.utils.datetime import to_aware_utc
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind

#: Asset kinds an agent task can credit as a file/document-shaped deliverable
#: output. Governed ontology operations are a distinct deliverable kind
#: handled separately (see ``_fresh_run_ontology_operations`` and
#: ``validate_required_outputs``) because they carry no file bytes.
DELIVERABLE_ASSET_KINDS = {
    AssetKind.DATATABLE.value,
    AssetKind.DOCUMENT.value,
    AssetKind.DOCUMENT_WORKSPACE.value,
    AssetKind.FILE.value,
}

#: Whole-word signals that a task's output contract asks for a document/report
#: deliverable. Matched on word boundaries so "reports"/"reported" (e.g. a
#: contract whose verification reads "agent reports completion") does not
#: spuriously demand a file the task never produces. "docx"/"pdf" are included
#: as words because a bare-word format hint ("format: docx") is a real signal;
#: ``\b`` still matches them inside ".docx"/".pdf" too.
_DOCUMENT_CONTRACT_WORD_TOKENS = ("document", "report", "docx", "pdf")
_DOCUMENT_CONTRACT_WORD_RE = re.compile(
    r"\b(" + "|".join(re.escape(token) for token in _DOCUMENT_CONTRACT_WORD_TOKENS) + r")\b"
)
#: File-extension signals kept as substring/suffix matches: an extension is a
#: document ask regardless of the surrounding characters (e.g.
#: "weekly_audit_report.docx", where "report" has no word boundary).
_DOCUMENT_CONTRACT_EXTENSION_TOKENS = (".docx", ".pdf")


def _contract_wants_document(output_contract: dict[str, Any]) -> bool:
    """True when the output contract asks for a document/report deliverable."""
    serialized = json.dumps(output_contract, sort_keys=True).lower()
    if any(ext in serialized for ext in _DOCUMENT_CONTRACT_EXTENSION_TOKENS):
        return True
    return bool(_DOCUMENT_CONTRACT_WORD_RE.search(serialized))


def _produced_during_run(
    freshness_signal: datetime | None,
    started_at: datetime | None,
) -> bool:
    """True when an asset's freshness signal falls at/after the run start.

    Scheduled agent tasks can surface assets from earlier runs (re-attached
    conversation assets, reopened workspace tabs), so output discovery must
    only credit assets produced during the current run. ``run_node.started_at``
    is stamped by ``mark_node_running`` before the agent loop executes, so it
    is always set on this path; if either timestamp is ever missing we fail
    closed (treat the candidate as stale) because crediting a prior run's
    output would let a run that produced nothing pass
    ``validate_required_outputs``.
    """
    if freshness_signal is None or started_at is None:
        return False
    return to_aware_utc(freshness_signal) >= to_aware_utc(started_at)


def document_workspace_has_generated_content(workspace: DocumentWorkspace) -> bool:
    return bool((workspace.materialized_text or "").strip())


__all__ = [
    "DELIVERABLE_ASSET_KINDS",
    "_contract_wants_document",
    "_produced_during_run",
    "document_workspace_has_generated_content",
]
