"""run_python ``plan_deliverable``: a sectioned outline bound to real sources.

A live agent met a 20-page request by writing two pages from
conversation memory — zero document reads — and arguing the corpus
could not support more. The plan turns the drafting loop into a
contract: the agent declares the deliverable's sections and the project
documents each section will draw from (ids validated against the
project), and ``deliver_file`` then refuses the delivery until every
declared source appears in the conversation's research-coverage ledger
(written only by content-returning retrieval tools). Re-registering a
plan replaces it, so trimming scope stays possible — but it is an
explicit, visible act rather than silent under-delivery.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from backend.core.agent.run_python.provenance_records import (
    record_deliverable_plan,
)
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access

_MAX_SECTIONS = 40
_MAX_SOURCES = 200


def register_deliverable_plan(
    *,
    session_factory,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    auth_user: AuthUser | None,
    user_id: uuid.UUID,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    filename = Path(str(tool_input.get("path") or "")).name.strip()
    if not filename:
        return {"error": "path is required for plan_deliverable (the deliverable filename)"}
    raw_sections = tool_input.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        return {"error": "sections is required: a non-empty list of {title, source_document_ids}"}
    if len(raw_sections) > _MAX_SECTIONS:
        return {"error": f"too many sections ({len(raw_sections)}); max {_MAX_SECTIONS}"}

    sections: list[dict[str, Any]] = []
    declared: list[uuid.UUID] = []
    for index, raw in enumerate(raw_sections):
        if not isinstance(raw, dict):
            return {
                "error": (
                    f"sections[{index}] must be an object with title "
                    "and source_document_ids"
                )
            }
        title = str(raw.get("title") or "").strip()
        if not title:
            return {"error": f"sections[{index}] is missing a title"}
        ids: list[str] = []
        for raw_id in raw.get("source_document_ids") or []:
            try:
                parsed = uuid.UUID(str(raw_id))
            except (TypeError, ValueError):
                return {
                    "error": (
                        f"sections[{index}] ({title!r}) has an invalid document id "
                        f"{raw_id!r}; use ids returned by search or list_documents"
                    )
                }
            declared.append(parsed)
            ids.append(str(parsed))
        sections.append({"title": title[:256], "document_ids": ids})

    titles = [section["title"] for section in sections]
    if len(set(titles)) != len(titles):
        duplicate = next(t for t in titles if titles.count(t) > 1)
        return {
            "error": (
                f"section titles must be unique; {duplicate!r} appears more "
                "than once (titles identify sections for mark_section_drafted)"
            )
        }
    distinct = list(dict.fromkeys(declared))
    if not distinct:
        return {
            "error": (
                "the plan declares no source documents at all; assign "
                "source_document_ids to the sections that draw on project "
                "material (use get_corpus_profile and search to find them)"
            )
        }
    if len(distinct) > _MAX_SOURCES:
        return {
            "error": (
                f"too many distinct source documents ({len(distinct)}); "
                f"max {_MAX_SOURCES}"
            )
        }

    with session_factory() as session:
        verify_project_access(
            session,
            project_id,
            auth_user or user_id,
            capability="asset.read.content",
        )
        unknown = _unknown_document_ids(session, project_id=project_id, ids=distinct)
    if unknown:
        listed = ", ".join(str(u) for u in unknown[:5])
        return {
            "error": (
                f"{len(unknown)} declared document id(s) do not exist in this "
                f"project (first: {listed}). Use real ids from search results "
                "or list_documents."
            )
        }

    target = tool_input.get("target_pages")
    target_pages = target if isinstance(target, int) and 0 < target <= 1000 else None
    workdir = session_workdir(conversation_id)
    record_deliverable_plan(
        workdir,
        filename=filename,
        plan={"target_pages": target_pages, "sections": sections},
        # Hash-gate baseline: marking a section drafted requires the
        # deliverable file's bytes to have changed since this point.
        content_sha=_deliverable_sha(workdir, filename),
    )
    result = {
        "ok": True,
        "filename": filename,
        "sections": len(sections),
        "distinct_source_documents": len(distinct),
        **({"target_pages": target_pages} if target_pages else {}),
        "message": (
            f"Plan registered for {filename!r}: {len(sections)} section(s) over "
            f"{len(distinct)} distinct source document(s). Read every declared "
            "source (search_documents / get_chunk_context) before delivering — "
            "delivery is refused while declared sources remain unread. Draft "
            "section by section: one run_python call per section, opening the "
            "existing file and appending — a single code block cannot hold a "
            "long document. After writing each section, record it with "
            "action=mark_section_drafted (path, section_title, summary). "
            "Re-register the plan to change scope."
        ),
    }
    # A page of cited synthesis digests roughly three source documents'
    # worth of material; flag plans that cannot plausibly carry their
    # target so the agent widens research before drafting, not after.
    if target_pages and len(distinct) < max(3, target_pages // 3):
        result["warning"] = (
            f"{len(distinct)} source document(s) is thin for a "
            f"{target_pages}-page target. Search for more sources and "
            "re-register a broader plan, or expect to fall short — and "
            "report the shortfall honestly with corpus numbers if you do."
        )
    return result


def mark_section_drafted(
    *,
    conversation_id: uuid.UUID,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    """Record that one planned section now exists in the deliverable file.

    Hash-gated: the deliverable's bytes must differ from the last
    accepted mark (or from registration), so a narration-only loop that
    marks sections without writing anything fails closed. This verifies
    that work happened — content quality remains verify_document's job.
    """
    from backend.core.agent.run_python.provenance_records import (
        load_data_provenance,
        record_section_drafted,
    )

    filename = Path(str(tool_input.get("path") or "")).name.strip()
    if not filename:
        return {"error": "path is required for mark_section_drafted (the deliverable filename)"}
    section_title = str(tool_input.get("section_title") or "").strip()
    if not section_title:
        return {"error": "section_title is required for mark_section_drafted"}
    digest = str(tool_input.get("summary") or "").strip()
    if not 30 <= len(digest) <= 500:
        return {
            "error": (
                "summary must be 30-500 characters: a real digest of what "
                "the section establishes (its key claims and the terminology "
                "it introduces), used to keep later sections consistent"
            )
        }

    workdir = session_workdir(conversation_id)
    record = load_data_provenance(workdir)
    plan = record["deliverable_plans"].get(filename)
    if plan is None:
        registered = sorted(record["deliverable_plans"])
        return {
            "error": (
                f"no plan is registered for {filename!r}"
                + (f" (registered plans: {', '.join(registered)})" if registered else "")
                + "; register one first with action=plan_deliverable"
            )
        }
    by_title = {section["title"]: section for section in plan["sections"]}
    section = by_title.get(section_title)
    if section is None or section["status"] == "drafted":
        pending = [s["title"] for s in plan["sections"] if s["status"] == "pending"]
        problem = (
            "is already marked drafted"
            if section is not None
            else "does not match a registered section title exactly"
        )
        return {
            "error": (
                f"{section_title!r} {problem}. Pending sections: "
                + ("; ".join(pending) if pending else "none — the plan is fully drafted")
            )
        }

    content_sha = _deliverable_sha(workdir, filename)
    if not content_sha:
        return {
            "error": (
                f"outputs/{filename} does not exist yet — write the section "
                "into the file with action=run before marking it drafted"
            )
        }
    if content_sha == plan["last_mark_sha"]:
        return {
            "error": (
                f"outputs/{filename} has not changed since the last drafted "
                "section — write this section into the file with action=run "
                "first, then mark it"
            )
        }

    record_section_drafted(
        workdir,
        filename=filename,
        section_title=section_title,
        digest=digest,
        content_sha=content_sha,
    )
    drafted = sum(1 for s in plan["sections"] if s["status"] == "drafted") + 1
    total = len(plan["sections"])
    remaining = [
        s["title"]
        for s in plan["sections"]
        if s["status"] == "pending" and s["title"] != section_title
    ]
    return {
        "ok": True,
        "filename": filename,
        "section_title": section_title,
        "sections_drafted": drafted,
        "sections_total": total,
        "message": (
            f"Recorded {section_title!r} as drafted ({drafted}/{total}). "
            + (
                f"Next pending section: {remaining[0]!r}."
                if remaining
                else "All sections drafted — verify_document and deliver_file next."
            )
        ),
    }


def _deliverable_sha(workdir: Path, filename: str) -> str:
    """sha256 of the deliverable file under outputs/, or "" if absent."""
    import hashlib

    target = workdir / "outputs" / filename
    try:
        with target.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()
    except OSError:
        return ""


def _unknown_document_ids(
    session, *, project_id: uuid.UUID, ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    from sqlmodel import col, select

    from backend.models.documents.documents import Document

    found = set(
        session.exec(
            select(Document.id)
            .where(col(Document.id).in_(ids))
            .where(Document.project_id == project_id)
            .where(col(Document.deleted_at).is_(None))
            .where(col(Document.archived_at).is_(None))
        ).all()
    )
    return [item for item in ids if item not in found]
