"""run_python ``deliver_file``: publish or revise a session file as a File asset.

Delivery is revise-aware: when the conversation already has an
agent-generated File asset with the same filename, the asset is revised
in place (same id, new blob, bumped version) so existing links, citation
pills, and conversation-asset cards stay valid. ``deliver_as_new=True``
forces a fresh asset; a filename the conversation has never delivered
always creates one.
"""

from __future__ import annotations

import hashlib
import mimetypes
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from sqlmodel import Session

from backend.core.agent._source_refs import source_ref
from backend.core.agent.agent_project_assets import record_generated_file_asset
from backend.core.agent.artifact_materialization_tool import _optional_text
from backend.core.agent.generated_file_revision import (
    find_revisable_file_asset,
    list_conversation_deliverable_filenames,
    revise_generated_file_asset,
)
from backend.core.agent.provenance import provenance_marker
from backend.core.agent.run_python.bounded_file import (
    SessionFileReadError,
    SessionFileTooLarge,
    read_bounded_file,
)
from backend.core.agent.run_python.provenance_records import (
    load_data_provenance,
    load_stage_query_counts,
    record_delivery,
    record_variant_override_warning,
    unverified_renderable_document_reason,
    variant_override_warned,
)
from backend.core.agent.run_python.research_coverage import (
    project_document_count,
    research_coverage_summary,
    research_gate_reason,
)
from backend.core.agent.run_python.session_executor import (
    MAX_DELIVER_BYTES,
    resolve_session_file,
    session_workdir,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.models.assets.edges import EmitterEnvelope
from backend.modules.assets import AssetKind


def _verified_page_count(workdir: Path, content: bytes) -> int | None:
    """Page count from this artifact's render-verify pass, matched by hash."""
    digest = hashlib.sha256(content).hexdigest()
    for record in load_data_provenance(workdir).get("verified", []):
        if record.get("sha256") == digest and record.get("rendered_pages"):
            return int(record["rendered_pages"])
    return None


#: Duplicated long paragraphs tolerated before a .docx delivery is
#: refused as padded. The live incident shipped ten copies of one
#: sentence (nine duplicates); legal documents legitimately repeat some
#: boilerplate (recitals, signature blocks, mandated clauses), so the
#: hard block sits well above that while the verify caption still flags
#: every duplicate as advisory signal.
_MAX_REPEATED_PARAGRAPHS = 7


def _docx_padding_reason(relative: str, content: bytes) -> str | None:
    """Why this .docx is too padded to deliver, or None when it is clean."""
    if not relative.lower().endswith(".docx"):
        return None
    from backend.core.agent.run_python.verify import scan_docx_structure

    structure = scan_docx_structure(content)
    # An unparseable docx reports no repeat count and passes here: it
    # cannot reach delivery anyway, because render-verify (which had to
    # parse and render these exact bytes) is checked first.
    repeated = structure.get("repeated_paragraphs", 0)
    if not isinstance(repeated, int) or repeated <= _MAX_REPEATED_PARAGRAPHS:
        return None
    example = structure.get("repeated_paragraph_example") or ""
    return (
        f"{relative!r} contains {repeated} duplicated paragraph(s) — for "
        f"example {example!r} appears repeatedly. Repeating content to "
        "inflate a document's length is padding and may not be delivered. "
        "Replace the duplicates with substantive material drawn from the "
        "project documents (use get_corpus_profile and search to find "
        "unread sources), or deliver an honestly shorter document and "
        "tell the user exactly why the requested length is not reachable."
    )


_OOXML_SPREADSHEET_MIME_TYPES = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel.sheet.macroenabled.12",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
        "application/vnd.ms-excel.template.macroenabled.12",
    }
)
_OOXML_SPREADSHEET_SUFFIXES = frozenset({".xlsx", ".xlsm", ".xltx", ".xltm"})


def _native_file_delivery_error(filename: str, content_type: str, content: bytes) -> str | None:
    suffix = Path(filename).suffix.lower()
    if (
        suffix not in _OOXML_SPREADSHEET_SUFFIXES
        and content_type not in _OOXML_SPREADSHEET_MIME_TYPES
    ):
        return None
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(
            BytesIO(content),
            read_only=True,
            keep_vba=suffix in {".xlsm", ".xltm"},
        )
        workbook.close()
    except (BadZipFile, KeyError, OSError, ValueError) as exc:
        return (
            f"{filename!r} is not a readable Excel workbook: {type(exc).__name__}: {exc}. "
            "Open and validate the workbook bytes in code before calling deliver_file."
        )
    return None


def _near_variant_deliverable(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
    filename: str,
) -> str | None:
    """An existing deliverable this filename is probably a rename of.

    Catches the "Report.docx -> Report_Extended.docx" drift that silently
    forks deliverables: same extension, and one normalized stem is a
    prefix of the other. Exact matches are handled by the revise path
    before this runs.
    """
    new_path = Path(filename)
    new_stem = _normalized_stem(new_path.stem)
    if not new_stem:
        return None
    for existing in list_conversation_deliverable_filenames(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
    ):
        existing_path = Path(existing)
        if existing_path.suffix.lower() != new_path.suffix.lower():
            continue
        existing_stem = _normalized_stem(existing_path.stem)
        if not existing_stem or existing_stem == new_stem:
            continue
        shorter, longer = sorted((existing_stem, new_stem), key=len)
        if len(shorter) >= 8 and longer.startswith(shorter):
            return existing
    return None


def _normalized_stem(stem: str) -> str:
    return "".join(ch for ch in stem.lower() if ch.isalnum())


def deliver_session_file(
    *,
    session_factory,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    auth_user: AuthUser | None,
    emitter: EmitterEnvelope,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    relative = str(tool_input.get("path") or "")
    workdir = session_workdir(conversation_id)
    source_path = resolve_session_file(workdir, relative)
    try:
        content = read_bounded_file(source_path, max_bytes=MAX_DELIVER_BYTES)
    except SessionFileTooLarge:
        limit_mb = MAX_DELIVER_BYTES // (1024 * 1024)
        return {"error": f"{relative!r} exceeds the {limit_mb}MB delivery limit"}
    except SessionFileReadError as exc:
        return {"error": str(exc)}
    if not content:
        return {"error": f"{relative!r} is empty; finish the artifact before delivering"}
    unverified = unverified_renderable_document_reason(workdir, relative, content)
    if unverified:
        return {"error": unverified}
    padding = _docx_padding_reason(relative, content)
    if padding:
        return {"error": padding}
    filename = source_path.name
    rendered_pages = _verified_page_count(workdir, content)
    content_type = (
        str(tool_input.get("content_type") or "").strip()
        or mimetypes.guess_type(filename)[0]
        or "application/octet-stream"
    )
    native_error = _native_file_delivery_error(filename, content_type, content)
    if native_error:
        return {"error": native_error}
    display_name = _optional_text(tool_input.get("display_name"), limit=1024)
    summary = _optional_text(tool_input.get("summary"), limit=2_000)
    text = _optional_text(tool_input.get("text"), limit=200_000)
    role = _optional_text(tool_input.get("role"), limit=128) or "agent_generated_artifact"
    deliver_as_new = bool(tool_input.get("deliver_as_new"))
    with session_factory() as session:
        # One access check with the strongest credential available: the
        # AuthUser carries the same principal as user_id plus admin
        # context, so a second user_id check would be redundant.
        project = verify_project_access(
            session,
            project_id,
            auth_user or user_id,
            capability="asset.read.content",
        )
        revisable = (
            None
            if deliver_as_new
            else find_revisable_file_asset(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                conversation_id=conversation_id,
                filename=filename,
            )
        )
        if revisable is None:
            variant_of = _near_variant_deliverable(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                conversation_id=conversation_id,
                filename=filename,
            )
            if variant_of is not None and not deliver_as_new:
                return {
                    "error": (
                        f"{filename!r} looks like a variant of "
                        f"{variant_of!r}, which you already delivered in this "
                        "conversation. If the user asked you to revise, "
                        "expand, update, or fix that deliverable, re-deliver "
                        f"it as {variant_of!r} (same filename — it keeps the "
                        "asset id and bumps the version, so the user's "
                        "existing links stay valid). Only use "
                        "deliver_as_new=true if the user explicitly wants a "
                        f"separate document coexisting with {variant_of!r}."
                    )
                }
            # deliver_as_new does not silently override the variant guard:
            # the live failure mode is a model renaming a revision and
            # forcing a new asset, so the first override attempt per
            # filename bounces once more and a repeat is taken as a
            # deliberate confirmation.
            if variant_of is not None and not variant_override_warned(
                workdir, filename
            ):
                record_variant_override_warning(workdir, filename=filename)
                return {
                    "error": (
                        f"You set deliver_as_new=true, but {filename!r} "
                        f"still looks like a variant of {variant_of!r} from "
                        "this conversation. A request to revise, expand, "
                        "update, or fix a deliverable must re-deliver it as "
                        f"{variant_of!r} — a renamed copy strands the user's "
                        "existing links and version history. If the user "
                        "explicitly asked for a separate document to coexist "
                        f"with {variant_of!r}, retry this exact call and it "
                        "will be accepted."
                    )
                }
        corpus_documents = project_document_count(session, project_id)
        research_block = research_gate_reason(
            session,
            workdir,
            conversation_id=conversation_id,
            project_id=project_id,
            filename=filename,
            corpus_documents=corpus_documents,
            rendered_pages=rendered_pages,
        )
        if research_block:
            return {"error": research_block}
        coverage = research_coverage_summary(
            conversation_id=conversation_id, corpus_documents=corpus_documents
        )
        if revisable is not None:
            file_asset, attached, records, version = revise_generated_file_asset(
                session,
                file_asset=revisable[0],
                attached=revisable[1],
                conversation_id=conversation_id,
                project_id=project_id,
                tenant_id=project.tenant_id,
                actor_id=user_id,
                content=content,
                content_type=content_type,
                display_name=display_name,
                summary=summary,
                text=text,
                source="run_python_session",
                role=role,
                emitter=emitter,
            )
        else:
            file_asset, attached, records = record_generated_file_asset(
                session,
                conversation_id=conversation_id,
                project_id=project_id,
                tenant_id=project.tenant_id,
                actor_id=user_id,
                content=content,
                filename=filename,
                content_type=content_type,
                display_name=display_name,
                summary=summary,
                text=text,
                source="run_python_session",
                role=role,
                emitter=emitter,
            )
            version = 1
        session.commit()
        asset_id = file_asset.id
        asset_name = file_asset.name
        asset_filename = file_asset.filename
        asset_content_type = file_asset.content_type
        asset_size_bytes = file_asset.size_bytes
        conversation_asset_id = attached.id
    # Delivery ledger: the deliverable manifest reads this to decide
    # whether the plan's artifact has shipped since registration.
    record_delivery(
        workdir,
        filename=filename,
        sha256=hashlib.sha256(content).hexdigest(),
        version=version,
        rendered_pages=rendered_pages,
    )
    revised = version > 1
    message = (
        f"Revised {asset_filename} in place (version {version}); "
        "existing links to the asset stay valid."
        if revised
        else f"Delivered {asset_filename} as a downloadable file asset."
    )
    if rendered_pages:
        message += (
            f" The verified render is {rendered_pages} page"
            f"{'s' if rendered_pages != 1 else ''} long — check that against "
            "any length the user asked for before declaring the task complete."
        )
    if coverage is not None:
        message += (
            f" Research coverage: content retrieved from "
            f"{coverage['documents_read']} of {coverage['documents_total']} "
            "project documents this session."
        )
    message += (
        " If this completes the conversation goal, finish any remaining "
        "summary and then call update_goal(status='complete')."
    )
    result = {
        "render_hint": "artifact_materialized",
        "asset": {
            "asset_kind": AssetKind.FILE.value,
            "asset_id": str(asset_id),
            "display_name": asset_name,
            "filename": asset_filename,
            "content_type": asset_content_type,
            "size_bytes": asset_size_bytes,
            "conversation_asset_id": str(conversation_asset_id),
            "download_formats": ["original", "txt"],
            "version": version,
            **({"rendered_pages": rendered_pages} if rendered_pages else {}),
        },
        "message": message,
        **({"research_coverage": coverage} if coverage is not None else {}),
        "source_refs": [
            source_ref(
                kind=AssetKind.FILE,
                asset_id=asset_id,
                locator={"surface": "original_blob", "filename": asset_filename},
                label=asset_name,
                edge_type="generated_from",
            )
        ],
    }
    # Data-provenance contract: when every stage_query this session failed,
    # the artifact cannot have been built from project table data. Surface
    # that on the deliver result (visible in the activity feed) instead of
    # hard-blocking, because non-data artifacts are legitimately delivered.
    counts = load_stage_query_counts(workdir)
    if counts["failed"] and not counts["succeeded"]:
        result["data_provenance_warning"] = (
            f"Every project-data query (stage_query) in this session failed "
            f"({counts['failed']} failed, 0 succeeded), so this artifact "
            "could not have been built from project table data. Verify it "
            "does not contain fabricated or placeholder figures."
        )
    return provenance_marker(result, records=records)


__all__ = ["deliver_session_file"]
