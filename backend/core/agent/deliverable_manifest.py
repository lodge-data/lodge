"""Live state of a conversation's registered deliverables.

The manifest joins the deliverable plan (sections with drafted/pending
status and digests), the research-coverage read ledger, the verified
render record, and the delivery ledger — all from the session provenance
record, via a pure read that never creates session directories. Three
consumers: the loop's continuation cascade (re-surfaces it on idle
turns), the update_goal completion audit, and future pipeline gates.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from backend.core.agent.run_python.provenance_records import (
    load_conversation_provenance,
)

_DIGEST_PREVIEW_CHARS = 80
_DRAFTED_SHOWN = 2
_PENDING_SHOWN = 3


@dataclass(frozen=True)
class SectionState:
    title: str
    document_ids: list[str]
    status: str  # "pending" | "drafted"
    digest: str


@dataclass(frozen=True)
class DeliverableManifest:
    filename: str
    target_pages: int | None
    registered_at: str
    sections: list[SectionState]
    unread_declared: list[str]
    verified_pages: int | None
    delivered: bool

    @property
    def pending_sections(self) -> list[SectionState]:
        return [s for s in self.sections if s.status == "pending"]

    @property
    def drafted_sections(self) -> list[SectionState]:
        return [s for s in self.sections if s.status == "drafted"]


def load_deliverable_manifests(
    conversation_id: uuid.UUID,
) -> list[DeliverableManifest]:
    """All registered plans joined with live coverage/render/delivery state."""
    record = load_conversation_provenance(conversation_id)
    read_ids = set(record["documents_read"])
    manifests = []
    for filename, plan in record["deliverable_plans"].items():
        sections = [
            SectionState(
                title=section["title"],
                document_ids=list(section["document_ids"]),
                status=section["status"],
                digest=section["digest"],
            )
            for section in plan["sections"]
        ]
        declared: list[str] = []
        for section in sections:
            declared.extend(section.document_ids)
        unread = [d for d in dict.fromkeys(declared) if d not in read_ids]
        verified = [
            item["rendered_pages"]
            for item in record["verified"]
            if Path(item["path"]).name == filename and item["rendered_pages"]
        ]
        registered_at = plan["registered_at"]
        delivered = any(
            item["filename"] == filename
            and (not registered_at or item["delivered_at"] >= registered_at)
            for item in record["delivered"]
        )
        manifests.append(
            DeliverableManifest(
                filename=filename,
                target_pages=plan["target_pages"],
                registered_at=registered_at,
                sections=sections,
                unread_declared=unread,
                verified_pages=max(verified) if verified else None,
                delivered=delivered,
            )
        )
    manifests.sort(key=lambda m: m.registered_at, reverse=True)
    return manifests


def incomplete_reasons(manifest: DeliverableManifest) -> list[str]:
    """Why this deliverable is unfinished; empty when it is done."""
    reasons = []
    if manifest.pending_sections:
        reasons.append(
            f"{len(manifest.pending_sections)} of {len(manifest.sections)} "
            "sections undrafted"
        )
    if manifest.unread_declared:
        reasons.append(
            f"{len(manifest.unread_declared)} declared source document(s) unread"
        )
    if not manifest.delivered:
        reasons.append("no delivered asset since the plan was registered")
    return reasons


def render_manifest(manifest: DeliverableManifest, *, max_chars: int = 900) -> str:
    """Compact text form for continuation prompts and audit errors."""
    target = (
        f"target {manifest.target_pages} pages"
        if manifest.target_pages
        else "no page target"
    )
    pages = (
        f"verified render so far: {manifest.verified_pages} pages"
        if manifest.verified_pages
        else "not render-verified yet"
    )
    drafted = manifest.drafted_sections
    pending = manifest.pending_sections
    lines = [
        f"Plan: {manifest.filename} — {target}; {pages}.",
        f"Drafted {len(drafted)}/{len(manifest.sections)} sections:",
    ]
    for section in drafted[-_DRAFTED_SHOWN:]:
        digest = section.digest[:_DIGEST_PREVIEW_CHARS]
        lines.append(f'  - {section.title}: "{digest}"')
    if len(drafted) > _DRAFTED_SHOWN:
        lines.append(f"  (and {len(drafted) - _DRAFTED_SHOWN} more drafted)")
    if pending:
        first = pending[0]
        read = len(first.document_ids) - sum(
            1 for d in first.document_ids if d in manifest.unread_declared
        )
        unread_hint = next(
            (d for d in first.document_ids if d in manifest.unread_declared), None
        )
        lines.append(
            f"Next pending section: {first.title!r} — sources read "
            f"{read}/{len(first.document_ids)}"
            + (f" (unread: {unread_hint[:8]}...)" if unread_hint else "")
        )
        others = [s.title for s in pending[1 : 1 + _PENDING_SHOWN]]
        if others:
            tail = len(pending) - 1 - len(others)
            lines.append(
                "Also pending: "
                + "; ".join(repr(t) for t in others)
                + (f" (and {tail} more)" if tail > 0 else "")
            )
    if not manifest.delivered:
        lines.append("Not delivered since registration.")
    text = "\n".join(lines)
    return text[:max_chars]
