"""Research-coverage accounting for document deliverables.

The conversation's read ledger (``documents_read`` in the session
provenance record, written only by content-returning retrieval tools)
is compared against the project corpus and any registered deliverable
plan at delivery time. A live agent answered a 20-page request with two
pages written from conversation memory — zero document reads — so
delivery now (a) refuses a planned deliverable while declared sources
remain unread, (b) warn-once bounces a document delivered with zero
research in a documents-rich project, and (c) stamps every delivery
with its coverage numbers so under-research is visible instead of
narrated away.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from backend.core.agent.run_python.provenance_records import (
    load_deliverable_plan,
    load_documents_read,
    load_stage_query_counts,
    record_research_override_warning,
    record_target_override_warning,
    research_override_warned,
    target_override_warned,
)

#: Projects smaller than this skip the zero-research gate: with a
#: handful of documents the agent plausibly knows them from attachments
#: and conversation context alone.
_MIN_CORPUS_FOR_GATE = 10

#: A render below this fraction of the plan's own page target bounces
#: once. The live failure delivered 2 pages against a self-registered
#: 20-page target without ever connecting the two numbers.
_TARGET_SHORTFALL_FRACTION = 0.5


def research_gate_reason(
    session,
    workdir: Path,
    *,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    filename: str,
    corpus_documents: int,
    rendered_pages: int | None = None,
) -> str | None:
    """Why this delivery is refused for research coverage, or None."""
    read_ids = load_documents_read(conversation_id)

    plan = load_deliverable_plan(workdir, filename)
    if plan is not None:
        declared: list[str] = []
        for section in plan["sections"]:
            declared.extend(section["document_ids"])
        unread = [d for d in dict.fromkeys(declared) if d not in read_ids]
        if unread:
            titles = _document_titles(session, unread[:5], project_id=project_id)
            listed = "; ".join(
                titles.get(d, d) for d in unread[:5]
            )
            return (
                f"Your registered plan for {filename!r} declares "
                f"{len(unread)} source document(s) you have not read yet "
                f"(first: {listed}). Read them with search_documents or "
                "get_chunk_context before delivering, or re-register the "
                "plan without them — silently delivering below the planned "
                "coverage is not an option."
            )
        shortfall = _target_shortfall_reason(
            workdir,
            filename=filename,
            target_pages=plan["target_pages"],
            rendered_pages=rendered_pages,
        )
        if shortfall:
            return shortfall

    if not filename.lower().endswith(".docx"):
        return None
    if corpus_documents < _MIN_CORPUS_FOR_GATE:
        return None
    if read_ids or load_stage_query_counts(workdir)["succeeded"] > 0:
        return None
    if research_override_warned(workdir, filename):
        return None
    record_research_override_warning(workdir, filename=filename)
    return (
        f"You are delivering {filename!r} without having retrieved content "
        f"from any of this project's {corpus_documents} documents in this "
        "session — "
        "the document can only contain conversation memory, not research. "
        "Use get_corpus_profile, search_documents, and get_chunk_context to "
        "read the relevant sources first (register the work with "
        "plan_deliverable for anything length-targeted). If this document "
        "genuinely needs no project sources, retry this exact call and it "
        "will be accepted."
    )


def _target_shortfall_reason(
    workdir: Path,
    *,
    filename: str,
    target_pages: int | None,
    rendered_pages: int | None,
) -> str | None:
    """Why the render is too far below the plan's own target, or None."""
    # Explicit None checks: a 0-page render must never read as "no
    # verify data" if _verified_page_count ever starts reporting zeros.
    if target_pages is None or rendered_pages is None:
        return None
    if rendered_pages >= target_pages * _TARGET_SHORTFALL_FRACTION:
        return None
    if target_override_warned(workdir, filename):
        return None
    record_target_override_warning(workdir, filename=filename)
    return (
        f"Your registered plan for {filename!r} targets {target_pages} "
        f"pages, but the verified render is {rendered_pages} page"
        f"{'s' if rendered_pages != 1 else ''}. Expand it section by "
        "section: one run_python call per planned section, opening the "
        "existing file and appending real cited synthesis from the sources "
        "you read — a single code block cannot hold a long document. If "
        "the target is genuinely unreachable, re-register the plan with an "
        "honest target (an explicit, visible decision) or retry this exact "
        "call to deliver at the current length — and then tell the user "
        "the target was missed and why, with corpus numbers."
    )


def research_coverage_summary(
    *, conversation_id: uuid.UUID, corpus_documents: int
) -> dict[str, int] | None:
    """Read-vs-corpus numbers for the deliver result, or None if docless."""
    if corpus_documents == 0:
        return None
    return {
        "documents_read": len(load_documents_read(conversation_id)),
        "documents_total": corpus_documents,
    }


def project_document_count(session, project_id: uuid.UUID) -> int:
    from sqlmodel import col, func, select

    from backend.models.documents.documents import Document

    return session.exec(
        select(func.count())
        .select_from(Document)
        .where(Document.project_id == project_id)
        .where(col(Document.deleted_at).is_(None))
        .where(col(Document.archived_at).is_(None))
    ).one()


def _document_titles(
    session, ids: list[str], *, project_id: uuid.UUID
) -> dict[str, str]:
    from sqlmodel import col, select

    from backend.models.documents.documents import Document

    parsed = []
    for raw in ids:
        try:
            parsed.append(uuid.UUID(raw))
        except (TypeError, ValueError):
            continue
    if not parsed:
        return {}
    # Plan ids were validated in-project at registration; the scope here
    # is defense in depth against ids whose project, deletion, or
    # archive state changed since.
    rows = session.exec(
        select(Document.id, Document.title)
        .where(col(Document.id).in_(parsed))
        .where(Document.project_id == project_id)
        .where(col(Document.deleted_at).is_(None))
        .where(col(Document.archived_at).is_(None))
    ).all()
    return {str(doc_id): title for doc_id, title in rows if title}
