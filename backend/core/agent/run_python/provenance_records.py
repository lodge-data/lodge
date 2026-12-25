"""Session data-provenance records for the run_python sandbox.

One JSON record per session (``<conversation_id>.provenance.json``, a
sibling of the session container — outside the sandbox's writable root,
so sandboxed code cannot forge it) tracks what the session did with
data: stage_query outcomes and exports, render-verify passes over
document deliverables, and near-variant override warnings. Tool-side
writers update it best-effort; the managed-pipelines completion gates
read it back after the loop ends.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from backend.core.agent.run_python.document_reads import (
    DocumentRead,
    document_read_records,
)
from backend.core.agent.run_python.session_executor import session_root


def data_provenance_path(workdir: Path) -> Path:
    """The session's provenance record.

    A sibling of the session container (``session_root()/<id>/``), NOT a
    file inside it: the OS sandbox mounts the whole container read-write
    (``writable_root=workdir.parent``), so anything inside it can be
    forged by sandboxed code. The verify gate, the variant-override
    state, and the research-coverage ledger read this record as ground
    truth and must stay out of reach.
    """
    return workdir.parent.parent / f"{workdir.parent.name}.provenance.json"


def conversation_provenance_path(conversation_id: uuid.UUID) -> Path:
    """Same record, addressed by conversation id (for non-session tools)."""
    return session_root() / f"{conversation_id}.provenance.json"


def load_data_provenance(workdir: Path) -> dict[str, Any]:
    return _load_normalized(data_provenance_path(workdir))


def _load_normalized(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if not isinstance(raw, dict):
        raw = {}
    return {
        "succeeded": _outcome_count(raw.get("succeeded")),
        "failed": _outcome_count(raw.get("failed")),
        "exports": _export_records(raw.get("exports")),
        "verified": _verified_records(raw.get("verified")),
        "variant_overrides": _string_list(raw.get("variant_overrides")),
        "research_overrides": _string_list(raw.get("research_overrides")),
        "target_overrides": _string_list(raw.get("target_overrides")),
        "documents_read": _string_list(raw.get("documents_read")),
        "document_reads": document_read_records(raw.get("document_reads")),
        "deliverable_plans": _plan_records(raw.get("deliverable_plans")),
        "delivered": _delivered_records(raw.get("delivered")),
    }


def load_conversation_provenance(conversation_id: uuid.UUID) -> dict[str, Any]:
    """Normalized record by conversation id — a pure read.

    Safe to call from the agent loop: builds the path directly so it
    never creates session directories or runs the TTL sweep.
    """
    return _load_normalized(conversation_provenance_path(conversation_id))


def load_stage_query_counts(workdir: Path) -> dict[str, int]:
    record = load_data_provenance(workdir)
    return {"succeeded": record["succeeded"], "failed": record["failed"]}


def _read_session_record(conversation_id: uuid.UUID) -> dict[str, Any]:
    """Raw session record by conversation id, for post-loop gate readers.

    Builds the path directly from the session root (instead of via
    ``session_workdir``) so a pure read never creates session directories or
    runs the TTL sweep. Missing or unreadable reads as empty.
    """
    record_path = session_root() / f"{conversation_id}.provenance.json"
    try:
        raw = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def load_stage_query_exports(conversation_id: uuid.UUID) -> list[dict[str, Any]]:
    """Successful stage_query exports the session recorded.

    Returns ``[{"staged_path": ..., "row_count": ...}, ...]``; consumed by
    the managed-pipelines artifact coverage gate.
    """
    return _export_records(_read_session_record(conversation_id).get("exports"))


def load_verified_documents(conversation_id: uuid.UUID) -> list[dict[str, Any]]:
    """Documents the session render-verified, with content hashes.

    Returns ``[{"path": ..., "rendered_pages": ..., "sha256": ...}, ...]``;
    consumed by the completion gate that requires a delivered document to
    have actually been rendered and inspected.
    """
    return _verified_records(_read_session_record(conversation_id).get("verified"))


def record_stage_query_outcome(
    workdir: Path, *, ok: bool, export: dict[str, Any] | None = None
) -> None:
    record = load_data_provenance(workdir)
    record["succeeded" if ok else "failed"] += 1
    if ok and export is not None:
        # stage_bytes reuses the same inputs/ path when identical bytes are
        # re-staged, so a repeated identical export replaces its earlier
        # record instead of double-counting rows toward coverage totals.
        # Distinct data always lands on a distinct (suffixed) path.
        record["exports"] = [
            item for item in record["exports"] if item["staged_path"] != export["staged_path"]
        ] + [export]
    _save(workdir, record)


def record_document_verified(workdir: Path, *, path: str, rendered_pages: int, sha256: str) -> None:
    record = load_data_provenance(workdir)
    record["verified"] = [item for item in record["verified"] if item["path"] != path] + [
        {"path": path, "rendered_pages": rendered_pages, "sha256": sha256}
    ]
    _save(workdir, record)


def record_documents_read(conversation_id: uuid.UUID, reads: Iterable[str | DocumentRead]) -> None:
    """Add documents whose content a tool returned to the read ledger.

    Written by the content-returning retrieval tools (search_documents,
    get_chunk_context) — discovery-only search hits do not count. A bare
    document id counts toward research coverage only (search results the
    agent was shown); a :class:`DocumentRead` is content the agent opened,
    and agent-run lineage turns it into a located document edge. Tool calls in the agent loop run
    sequentially, so the read-modify-write is unsynchronized; a lost
    update only under-counts reads, which degrades toward requiring more
    research, never less.
    """
    items = [item for item in reads if (item if isinstance(item, str) else item.document_id)]
    if not items:
        return
    path = conversation_provenance_path(conversation_id)
    record = _load_normalized(path)
    seen_ids = set(record["documents_read"])
    seen_reads = {DocumentRead(**entry) for entry in record["document_reads"]}
    changed = False
    for item in items:
        document_id = item if isinstance(item, str) else item.document_id
        if document_id not in seen_ids:
            seen_ids.add(document_id)
            record["documents_read"].append(document_id)
            changed = True
        if isinstance(item, DocumentRead) and item not in seen_reads:
            seen_reads.add(item)
            record["document_reads"].append(item.ledger_entry())
            changed = True
    if changed:
        _save_path(path, record)


def load_document_reads(conversation_id: uuid.UUID) -> list[DocumentRead]:
    """Every document read the agent opened, in first-read order."""
    path = conversation_provenance_path(conversation_id)
    return [DocumentRead(**entry) for entry in _load_normalized(path)["document_reads"]]


def load_documents_read(conversation_id: uuid.UUID) -> set[str]:
    """Document ids this conversation has retrieved content from."""
    path = conversation_provenance_path(conversation_id)
    return set(_load_normalized(path)["documents_read"])


def record_deliverable_plan(
    workdir: Path, *, filename: str, plan: dict[str, Any], content_sha: str = ""
) -> None:
    record = load_data_provenance(workdir)
    plan = dict(plan)
    plan["registered_at"] = _utc_now()
    plan["last_mark_sha"] = content_sha
    # Re-registration carries drafted state only for exact-title matches;
    # renamed or new sections start pending so the manifest stays honest.
    previous = record["deliverable_plans"].get(filename)
    if previous is not None:
        drafted = {
            section["title"]: section
            for section in previous["sections"]
            if section.get("status") == "drafted"
        }
        for section in plan.get("sections") or []:
            match = drafted.get(section.get("title"))
            if match is not None:
                section["status"] = "drafted"
                section["digest"] = match.get("digest", "")
        plan["last_mark_sha"] = previous.get("last_mark_sha") or content_sha
    record["deliverable_plans"][filename] = plan
    # A new plan re-arms the target-shortfall warning: a consumed token
    # must not let a re-registered (possibly unchanged) target deliver
    # short silently — each plan earns its own bounce.
    if filename in record["target_overrides"]:
        record["target_overrides"].remove(filename)
    _save(workdir, record)


def record_section_drafted(
    workdir: Path,
    *,
    filename: str,
    section_title: str,
    digest: str,
    content_sha: str,
) -> None:
    """Mark one plan section drafted; caller validates title and hash gate."""
    record = load_data_provenance(workdir)
    plan = record["deliverable_plans"].get(filename)
    if plan is None:
        return
    for section in plan["sections"]:
        if section["title"] == section_title:
            section["status"] = "drafted"
            section["digest"] = digest
    plan["last_mark_sha"] = content_sha
    _save(workdir, record)


def record_delivery(
    workdir: Path,
    *,
    filename: str,
    sha256: str,
    version: int,
    rendered_pages: int | None,
) -> None:
    """Append a delivery to the ledger the deliverable manifest reads."""
    record = load_data_provenance(workdir)
    record["delivered"].append(
        {
            "filename": filename,
            "sha256": sha256,
            "version": version,
            "rendered_pages": rendered_pages or 0,
            "delivered_at": _utc_now(),
        }
    )
    _save(workdir, record)


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def load_deliverable_plan(workdir: Path, filename: str) -> dict[str, Any] | None:
    return load_data_provenance(workdir)["deliverable_plans"].get(filename)


def record_research_override_warning(workdir: Path, *, filename: str) -> None:
    """Remember that the zero-research warning fired for ``filename``."""
    record = load_data_provenance(workdir)
    if filename not in record["research_overrides"]:
        record["research_overrides"].append(filename)
        _save(workdir, record)


def research_override_warned(workdir: Path, filename: str) -> bool:
    return filename in load_data_provenance(workdir)["research_overrides"]


def record_target_override_warning(workdir: Path, *, filename: str) -> None:
    """Remember that the target-shortfall warning fired for ``filename``."""
    record = load_data_provenance(workdir)
    if filename not in record["target_overrides"]:
        record["target_overrides"].append(filename)
        _save(workdir, record)


def target_override_warned(workdir: Path, filename: str) -> bool:
    return filename in load_data_provenance(workdir)["target_overrides"]


def record_variant_override_warning(workdir: Path, *, filename: str) -> None:
    """Remember that the near-variant override warning fired for ``filename``.

    The deliver guard warns exactly once per filename when the agent insists
    on ``deliver_as_new`` for a name that looks like a rename of an earlier
    deliverable; a repeat of the same call is then taken as confirmation.
    """
    record = load_data_provenance(workdir)
    if filename not in record["variant_overrides"]:
        record["variant_overrides"].append(filename)
        _save(workdir, record)


def variant_override_warned(workdir: Path, filename: str) -> bool:
    return filename in load_data_provenance(workdir)["variant_overrides"]


_RENDER_VERIFIED_SUFFIXES = frozenset({".docx", ".pptx"})


def unverified_renderable_document_reason(
    workdir: Path, relative: str, content: bytes
) -> str | None:
    """Why this document may not be delivered yet, or None when it is verified.

    Delivery requires a verify_document pass whose recorded content hash
    matches ``content`` — the bytes about to ship. A verify of an earlier
    version (the agent edited after verifying, or verified a different
    filename) does not count, because the delivered bytes were never seen.
    """
    if Path(relative).suffix.lower() not in _RENDER_VERIFIED_SUFFIXES:
        return None
    current_hash = hashlib.sha256(content).hexdigest()
    records = load_data_provenance(workdir)["verified"]
    matching = [item for item in records if item["path"] == relative]
    if any(item["sha256"] == current_hash for item in matching):
        return None
    if any(item["sha256"] == current_hash for item in records):
        # Same bytes verified under another path (e.g. verified, then
        # copied/renamed for delivery) — the content has been seen.
        return None
    if matching:
        return (
            f"{relative!r} was modified after its last verify_document pass. "
            "Render-verify the current file (run_python action=verify_document) "
            "and inspect the pages, then deliver."
        )
    return (
        f"{relative!r} has not been render-verified. Run "
        "run_python action=verify_document on this exact file, inspect the "
        "rendered pages, and then deliver."
    )


def _save(workdir: Path, record: dict[str, Any]) -> None:
    _save_path(data_provenance_path(workdir), record)


def _save_path(path: Path, record: dict[str, Any]) -> None:
    try:
        # A document search records its reads before any session made the folder.
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        # Best-effort bookkeeping: a record-write failure must not break the
        # tool call; downstream readers then see the last persisted record.
        return


def _outcome_count(value: Any) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _export_records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    records: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        staged_path = str(item.get("staged_path") or "").strip()
        row_count = item.get("row_count")
        if staged_path and isinstance(row_count, int) and row_count >= 0:
            records.append({"staged_path": staged_path, "row_count": row_count})
    return records


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]


def _plan_records(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    plans: dict[str, dict[str, Any]] = {}
    for filename, plan in value.items():
        if not isinstance(filename, str) or not isinstance(plan, dict):
            continue
        sections = []
        for section in plan.get("sections") or []:
            if not isinstance(section, dict):
                continue
            title = str(section.get("title") or "").strip()
            if title:
                # Legacy plans (pre-section-state) normalize to pending.
                status = section.get("status")
                sections.append(
                    {
                        "title": title,
                        "document_ids": _string_list(section.get("document_ids")),
                        "status": status if status == "drafted" else "pending",
                        "digest": str(section.get("digest") or ""),
                    }
                )
        target = plan.get("target_pages")
        plans[filename] = {
            "target_pages": target if isinstance(target, int) and target > 0 else None,
            "sections": sections,
            "registered_at": str(plan.get("registered_at") or ""),
            "last_mark_sha": str(plan.get("last_mark_sha") or ""),
        }
    return plans


def _delivered_records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    records: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        filename = str(item.get("filename") or "").strip()
        if filename:
            records.append(
                {
                    "filename": filename,
                    "sha256": str(item.get("sha256") or ""),
                    "version": _outcome_count(item.get("version")),
                    "rendered_pages": _outcome_count(item.get("rendered_pages")),
                    "delivered_at": str(item.get("delivered_at") or ""),
                }
            )
    return records


def _verified_records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    records: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if path:
            records.append(
                {
                    "path": path,
                    "rendered_pages": _outcome_count(item.get("rendered_pages")),
                    "sha256": str(item.get("sha256") or ""),
                }
            )
    return records
