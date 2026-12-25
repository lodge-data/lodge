"""Verify the document citations an operation run carries.

Convention: any object inside a run's parameters (including values an agent
reports, which merge onto the parameters) that has a ``source_document_id``
and a ``quote`` is a citation. It names where the quote is with ``page``
(1-based page number), ``chunk_index`` or ``chunk_id``::

    {"source_document_id": "<uuid>", "page": 4, "quote": "exact words"}

Citations are found at any depth (objects and arrays), each checked with the
document quote verifier, and the per-citation outcome is recorded on the run
under ``result["citation_verification"]`` so a reviewer sees which citations
were verified before deciding. The check never blocks approval or execution.

Only documents in the run's own project count: a citation to a document in
another project (or tenant), a deleted one, or one whose consent was revoked is
reported ``document_not_found``, exactly like a document that does not exist.
Checks run only for a caller who may read document content (capability and
export controls); otherwise each citation is ``not_verified`` with reason
``no_content_access``. The recorded match carries offsets and element ids,
never the matched source text. The work is bounded (see
``MAX_CHECKED_CITATIONS``); a citation past the bound is ``budget_exhausted``.
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from lodge_verbatim import prepare_quote
from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.document_citations.access import (
    citable_document,
    principal_can_read_content,
)
from backend.modules.document_citations.verification import (
    CitationInputError,
    DocumentQuoteVerifier,
    validate_quote,
)

CITATION_VERIFICATION_KEY = "citation_verification"
CITATION_VERIFICATION_SCHEMA = "lodge.citation-verification.v1"
#: Citations checked per run. This runs inside the write request that
#: proposes, edits or reports on the run, so the work is bounded: past the
#: count, or once ``RUN_TEXT_CHAR_BUDGET`` characters of page and chunk text
#: have been read, each remaining citation is recorded as ``budget_exhausted``.
MAX_CHECKED_CITATIONS = 100
RUN_TEXT_CHAR_BUDGET = 1_000_000
_MAX_DEPTH = 12


def _pointer_token(key: Any) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def find_citation_items(value: Any) -> list[tuple[str, dict[str, Any]]]:
    """Every citation object in ``value`` with its JSON pointer, in order."""

    found: list[tuple[str, dict[str, Any]]] = []

    def _walk(node: Any, pointer: str, depth: int) -> None:
        if depth > _MAX_DEPTH:
            return
        if isinstance(node, dict):
            if "source_document_id" in node and "quote" in node:
                found.append((pointer, node))
                return
            for key, child in node.items():
                _walk(child, f"{pointer}/{_pointer_token(key)}", depth + 1)
        elif isinstance(node, list):
            for index, child in enumerate(node):
                _walk(child, f"{pointer}/{index}", depth + 1)

    _walk(value, "", 0)
    return found


def _positive_int(value: Any, name: str, *, minimum: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise CitationInputError(f"{name} must be an integer >= {minimum}")
    return value


def _uuid_or_none(value: Any, name: str) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise CitationInputError(f"{name} must be a UUID") from exc


class _RunCitationChecker:
    """Checks one run's citations against its project's documents, reading
    each document's pages once and each distinct citation once."""

    def __init__(self, session: Session, run: OntologyOperationRun) -> None:
        self._session = session
        self._run = run
        self._verifiers: dict[uuid.UUID, DocumentQuoteVerifier | None] = {}
        self._memo: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.checked = 0

    @property
    def chars_loaded(self) -> int:
        return sum(v.chars_loaded for v in self._verifiers.values() if v is not None)

    @property
    def budget_left(self) -> bool:
        return self.checked < MAX_CHECKED_CITATIONS and self.chars_loaded < RUN_TEXT_CHAR_BUDGET

    def _verifier(self, document_id: uuid.UUID) -> DocumentQuoteVerifier | None:
        if document_id not in self._verifiers:
            document = citable_document(
                self._session,
                document_id,
                project_id=self._run.project_id,
                tenant_id=self._run.tenant_id,
            )
            self._verifiers[document_id] = (
                DocumentQuoteVerifier(self._session, document) if document is not None else None
            )
        return self._verifiers[document_id]

    def check(self, item: dict[str, Any]) -> dict[str, Any]:
        try:
            quote = validate_quote(item.get("quote"))
            document_id = _uuid_or_none(item.get("source_document_id"), "source_document_id")
            page = _positive_int(item.get("page"), "page", minimum=1)
            chunk_index = _positive_int(item.get("chunk_index"), "chunk_index", minimum=0)
            chunk_id = _uuid_or_none(item.get("chunk_id"), "chunk_id")
        except CitationInputError as exc:
            return {"status": "invalid_citation", "verified": False, "detail": str(exc)}
        key = (document_id, prepare_quote(quote).joined, page, chunk_id, chunk_index)
        if key in self._memo:
            return dict(self._memo[key])
        if not self.budget_left:
            return {
                "status": "budget_exhausted",
                "verified": False,
                "detail": (
                    f"not checked: a run checks at most {MAX_CHECKED_CITATIONS} citations "
                    f"and {RUN_TEXT_CHAR_BUDGET} characters of document text"
                ),
            }
        self.checked += 1
        verifier = self._verifier(document_id) if document_id is not None else None
        if verifier is None:
            outcome: dict[str, Any] = {"status": "document_not_found", "verified": False}
        else:
            try:
                # The where-else search reads whole documents; a batch skips it.
                verification = verifier.verify(
                    quote=quote,
                    page_number=page,
                    chunk_id=chunk_id,
                    chunk_index=chunk_index,
                    search_other_pages=False,
                )
            except CitationInputError as exc:
                outcome = {"status": "invalid_citation", "verified": False, "detail": str(exc)}
            else:
                match = dict(verification.match) if verification.match is not None else None
                if match is not None:
                    match.pop("matched_text", None)
                outcome = {
                    "status": verification.status,
                    "verified": verification.verified,
                    "match": match,
                    "detail": verification.detail,
                }
        self._memo[key] = outcome
        return dict(outcome)


def _item_ref(pointer: str, item: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": pointer,
        "source_document_id": str(item.get("source_document_id")),
        "page": item.get("page"),
        "chunk_index": item.get("chunk_index"),
        "chunk_id": item.get("chunk_id"),
    }


def record_run_citation_verification(
    session: Session,
    run: OntologyOperationRun,
    *,
    actor: Any,
    capabilities: frozenset[str] | None = None,
) -> None:
    """Verify the citations in ``run.parameters`` and record the outcome on
    ``run.result``. A run with no citations carries no verification key.

    ``actor`` is whoever supplied the values (an ``AuthUser`` or user id);
    ``capabilities`` are theirs when already resolved. Without content access
    nothing is read and every citation is recorded ``not_verified``."""

    items = find_citation_items(run.parameters or {})
    result = dict(run.result or {})
    if not items:
        if CITATION_VERIFICATION_KEY in result:
            result.pop(CITATION_VERIFICATION_KEY)
            run.result = result
            session.add(run)
        return
    if principal_can_read_content(
        session, project_id=run.project_id, principal=actor, capabilities=capabilities
    ):
        checker = _RunCitationChecker(session, run)
        outcomes = [{**_item_ref(p, item), **checker.check(item)} for p, item in items]
    else:
        outcomes = [
            {
                **_item_ref(p, item),
                "status": "not_verified",
                "verified": False,
                "reason": "no_content_access",
            }
            for p, item in items
        ]
    counts = Counter(outcome["status"] for outcome in outcomes)
    result[CITATION_VERIFICATION_KEY] = {
        "schema": CITATION_VERIFICATION_SCHEMA,
        "checked_at": datetime.now(UTC).isoformat(),
        "total": len(items),
        "unchecked": counts.get("budget_exhausted", 0) + counts.get("not_verified", 0),
        "counts": dict(counts),
        "all_verified": counts.get("verified", 0) == len(items),
        "items": outcomes,
    }
    run.result = result
    session.add(run)


__all__ = [
    "CITATION_VERIFICATION_KEY",
    "CITATION_VERIFICATION_SCHEMA",
    "MAX_CHECKED_CITATIONS",
    "RUN_TEXT_CHAR_BUDGET",
    "find_citation_items",
    "record_run_citation_verification",
]
