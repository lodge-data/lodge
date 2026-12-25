"""Write actions for document workspace agent control."""

# mypy: disable-error-code=attr-defined

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

import backend.core.wopi.uno_client as uno_client
from backend.api.document_workspaces.helpers import _add_source_workspace
from backend.core.agent.document_workspace.write_actions_native import (
    _coerce_native_replacements,
    _docx_text_nodes,
    _extract_docx_text_for_cache,
    _inspect_docx_native,
    _pdf_page_count,
    _render_pdf_page_images,
    _replace_docx_text_nodes,
)
from backend.core.agent.document_workspace.write_actions_python_docx_fallback import (
    _edit_docx_with_python_docx,
)
from backend.core.agent.provenance import emitter_from_invocation, provenance_marker
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_document_consent_active,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.wopi import get_lock_sync
from backend.core.wopi.blob_revisions import persist_new_docx_revision
from backend.core.wopi.seed import (
    WorkspaceSeedError,
    load_or_recover_docx_blob,
    pandoc_md_to_docx,
)
from backend.models.assets.provenance_operations import ORIGIN_AI_CREATED
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.document_workspaces.reextract import enqueue_reextract
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import (
    create_provenance_operation,
    document_text_units,
    replace_current_unit_provenance,
)

__all__ = [
    "DocumentWorkspaceWriteActionsMixin",
    "_coerce_native_replacements",
    "_docx_text_nodes",
    "_edit_docx_with_python_docx",
    "_extract_docx_text_for_cache",
    "_inspect_docx_native",
    "_pdf_page_count",
    "_render_pdf_page_images",
    "_replace_docx_text_nodes",
]


class DocumentWorkspaceWriteActionsMixin:
    def _branch_owned_workspace(self, session: Any, workspace: DocumentWorkspace) -> Any:
        """Fork a Main-owned workspace into the checked-out branch.

        Called once per write action, before the blob is rewritten and before
        any provenance operation is opened, so the revision, the provenance
        target, and the materialized text all land on the same branch-owned
        row instead of being refused at flush. That ordering is why the calls
        below keep only ``DocxRevision.blob_etag``: the fork inside
        ``persist_new_docx_revision`` is already a no-op by then, so the
        revision's workspace is the row they are holding.
        """
        return ensure_working_copy(
            session,
            workspace,
            resource_kind=AssetKind.DOCUMENT_WORKSPACE.value,
            display_name=workspace.name,
            actor_id=self._user_id,
        )

    def _create_from_document(self, tool_input: dict) -> dict[str, Any]:
        raw_source_id = tool_input.get("source_document_id")
        if not raw_source_id:
            return {"error": "source_document_id is required"}
        source_document_id = uuid.UUID(str(raw_source_id))
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            source = session.get(Document, source_document_id)
            if source is None or source.project_id != self._project_id:
                return {"error": "Source document not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            verify_document_consent_active(session, source.id)
            chunks = session.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == source.id)
                .order_by(col(DocumentChunk.chunk_index).asc())
            ).all()
            chunk_text = "\n\n".join(chunk.content for chunk in chunks)
            # Fallback when the source has no extracted chunks
            # (failed PDF extraction, metadata-only connectors,
            # not-yet-ingested doc) — without it the resulting
            # workspace would render empty and look broken.
            seeded_text = chunk_text or (
                f"# {source.title or 'Untitled source'}\n\n"
                "_The source document has no extracted text yet — "
                "start drafting here._"
            )
            workspace = _add_source_workspace(
                session,
                project_id=self._project_id,
                source_doc=source,
                actor_id=self._user_id,
                name=str(tool_input.get("name") or source.title),
                content_format="docx",
                materialized_text=seeded_text,
            )
            provenance_records = self._record_action_provenance(
                session,
                workspace,
                action="create_from_document",
                target_locator=self._whole_document_locator(),
                origin_class="asset_derived",
                mark_type="asset",
                traceability="whole_asset",
                extra={"source_document_id": str(source.id)},
            )
            publish_and_persist(
                session,
                build_domain_event(
                    verb="document_workspace.create",
                    asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                    asset_id=workspace.id,
                    project_id=self._project_id,
                    actor_id=self._user_id,
                    payload={"source_document_id": str(source.id), "agent": True},
                ),
            )
            session.commit()
            session.refresh(workspace)
            return provenance_marker(
                self._workspace_result(workspace, action="create_from_document"),
                records=provenance_records,
            )

    def _edit_text(self, tool_input: dict, *, append: bool) -> dict[str, Any]:
        text = tool_input.get("text")
        if not isinstance(text, str):
            return {"error": "text is required"}
        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            # Every workspace is docx-backed post-cutover (the migration
            # script seeded blobs for pre-existing rows; the create
            # endpoint seeds for new rows). The agent always routes
            # through the UNO sidecar so styling / tracked changes /
            # page layout survive the edit.
            if not workspace.blob_key:
                return {
                    "error": (
                        "Document workspace has no DOCX blob; "
                        "run workspace migration before editing."
                    )
                }
            return self._uno_edit_text(
                session,
                self._branch_owned_workspace(session, workspace),
                text,
                append=append,
                tool_input=tool_input,
            )

    # ------------------------------------------------------------------
    # UNO-routed writes (docx-backed workspaces)
    # ------------------------------------------------------------------

    def _uno_lock_guard(self, workspace_id: uuid.UUID) -> dict[str, Any] | None:
        """Check the WOPI lock for this workspace. Returns a clean
        agent-shaped error dict if a different lock is held, or
        ``None`` if it's safe to proceed.

        The guard exists because a user editing the doc in Collabora
        holds a WOPI lock on the same blob; if the agent writes a new
        revision out-of-band, Collabora's next save will 409 because
        its ``X-WOPI-ItemVersion`` no longer matches what we have on
        disk. The user would lose their unsaved edits. Reading the
        lock first and refusing the edit keeps both surfaces coherent.
        """
        try:
            current = get_lock_sync(file_id=str(workspace_id))
        except RuntimeError:
            # Redis is down — fail open. The blob write will still be
            # safe because Collabora's next save will catch the
            # ItemVersion mismatch and surface it to the user.
            return None
        if current is None:
            return None
        return {
            "error": (
                "Document is being edited by a user in Collabora; "
                "agent edits temporarily blocked. Try again in a moment, "
                "or ask the user to close the doc before retrying."
            )
        }

    def _load_current_blob(self, session: Any, workspace: DocumentWorkspace) -> bytes:
        """Read the workspace's current docx bytes from object storage.
        Raises if the workspace has no blob (caller already gated on
        ``workspace.blob_key`` but defensive). The bytes round-trip
        through the UNO sidecar for the actual transform."""
        try:
            current, recovered = load_or_recover_docx_blob(
                session,
                workspace,
                actor_id=self._user_id,
                label="agent: recover missing docx blob",
            )
        except WorkspaceSeedError as exc:
            raise ValueError(str(exc)) from exc
        if recovered:
            self._emit_agent_edit_event(
                session,
                workspace,
                mode="recover_missing_docx_blob",
                payload_extra={"blob_etag": str(workspace.blob_etag)},
            )
        return current

    def _emit_agent_edit_event(
        self,
        session: Any,
        workspace: DocumentWorkspace,
        *,
        mode: str,
        payload_extra: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {"mode": mode}
        if payload_extra:
            payload.update(payload_extra)
        publish_and_persist(
            session,
            build_domain_event(
                verb="document_workspace.agent_edit",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=workspace.id,
                project_id=self._project_id,
                actor_id=self._user_id,
                payload=payload,
            ),
        )

    def _uno_edit_text(
        self,
        session: Any,
        workspace: DocumentWorkspace,
        text: str,
        *,
        append: bool,
        tool_input: dict,
    ) -> dict[str, Any]:
        """``replace_text`` and ``append_text`` for docx-backed
        workspaces. Append uses UNO's append_paragraph (preserves
        styles). Replace currently treats ``text`` as plaintext that
        wholly supersedes the document body — implemented as a
        find_replace with an empty-anchor wildcard isn't exposed by
        UNO, so we use append_paragraph after clearing via find_replace
        of the existing text. For complex multi-paragraph replaces the
        agent should prefer ``replace_text_at`` (surgical) rather than
        ``replace_text`` (destructive)."""
        blocked = self._uno_lock_guard(workspace.id)
        if blocked:
            return blocked
        if not append and not workspace.blob_key:
            return {"error": "workspace has no docx blob"}
        try:
            if not append:
                new_bytes = pandoc_md_to_docx(text)
                mode = "replace_markdown_docx"
                action_label = "replace_text"
            else:
                current_bytes = self._load_current_blob(session, workspace)
                new_bytes = uno_client.append_paragraph(current_bytes, text=text)
                mode = "append_uno"
                action_label = "append_text"
        except uno_client.UnoSidecarUnavailable:
            try:
                current_bytes = self._load_current_blob(session, workspace)
                new_bytes = _edit_docx_with_python_docx(
                    current_bytes,
                    text=text,
                    append=append,
                )
                materialized_text = (
                    f"{workspace.materialized_text.rstrip()}\n\n{text}".strip()
                    if append
                    else text
                )
                mode = "append_python_docx_fallback" if append else "replace_python_docx_fallback"
                action_label = "append_text" if append else "replace_text"
                self._persist_materialized_text_with_agent_provenance(
                    session,
                    workspace,
                    materialized_text=materialized_text,
                    action=action_label,
                    target_locator=(
                        self._locator_for_append(workspace)
                        if append
                        else self._whole_document_locator()
                    ),
                    metadata_json={
                        "source": "python_docx_fallback",
                        "pending_reextract": True,
                    },
                )
            except ValueError as exc:
                return {"error": str(exc)}
        except uno_client.UnoSidecarError as exc:
            return {"error": f"UNO sidecar refused the edit: {exc.detail}"}
        except WorkspaceSeedError as exc:
            return {"error": f"DOCX renderer unavailable: {exc}"}
        except ValueError as exc:
            return {"error": str(exc)}

        new_etag = persist_new_docx_revision(
            session,
            workspace,
            new_bytes=new_bytes,
            label=f"agent: {action_label}",
            actor_id=self._user_id,
            origin_class=ORIGIN_AI_CREATED,
            emitter=emitter_from_invocation(
                self._invocation_context, fallback_user_id=self._user_id
            ),
            tool_name="document_workspace.agent_edit",
        ).blob_etag
        if not append:
            workspace.materialized_text = text
            session.add(workspace)
        target_locator = (
            self._locator_for_append(workspace) if append else self._whole_document_locator()
        )
        provenance_records = self._record_content_provenance(
            session,
            workspace,
            tool_input=tool_input,
            action=action_label,
            target_locator=target_locator,
            traceability="approximate" if append else "whole_asset",
            extra={"blob_etag": str(new_etag), "pending_reextract": True},
        )
        self._emit_agent_edit_event(
            session, workspace, mode=mode, payload_extra={"blob_etag": str(new_etag)}
        )
        session.commit()
        session.refresh(workspace)
        enqueue_reextract(workspace.id)
        return provenance_marker(
            self._workspace_result(workspace, action=action_label, include_text=True),
            records=provenance_records,
        )

    def _persist_materialized_text_with_agent_provenance(
        self,
        session: Any,
        workspace: DocumentWorkspace,
        *,
        materialized_text: str,
        action: str,
        target_locator: dict[str, Any],
        metadata_json: dict[str, Any],
    ) -> None:
        operation = create_provenance_operation(
            session,
            target_kind=AssetKind.DOCUMENT_WORKSPACE,
            target_id=workspace.id,
            project_id=workspace.project_id,
            operation_type=f"agent_{action}",
            emitter=emitter_from_invocation(
                self._invocation_context,
                fallback_user_id=self._user_id,
            ),
            tenant_id=workspace.tenant_id,
            metadata_json=metadata_json,
        )
        workspace.materialized_text = materialized_text
        session.add(workspace)
        replace_current_unit_provenance(
            session,
            operation=operation,
            units=document_text_units(materialized_text),
        )
        session.flush()

    def _replace_text_at(self, tool_input: dict) -> dict[str, Any]:
        """Surgical find/replace on a docx-backed workspace. Returns a
        clean error if the workspace is still BlockNote-backed (no
        blob_key) — partial replacements on the legacy editor don't
        make sense because the agent doesn't see the BlockNote JSON
        structure."""
        find_text = tool_input.get("find_text")
        replace_with = tool_input.get("replace_with", "")
        if not isinstance(find_text, str) or not find_text:
            return {"error": "find_text is required (non-empty string)"}
        if not isinstance(replace_with, str):
            return {"error": "replace_with must be a string (use '' to delete)"}
        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            if not workspace.blob_key:
                return {
                    "error": (
                        "replace_text_at requires a docx-backed workspace. This "
                        "workspace is still on the legacy BlockNote editor — "
                        "use replace_text or append_text instead."
                    )
                }
            workspace = self._branch_owned_workspace(session, workspace)
            blocked = self._uno_lock_guard(workspace.id)
            if blocked:
                return blocked
            try:
                current_bytes = self._load_current_blob(session, workspace)
                new_bytes, count = uno_client.find_replace(
                    current_bytes,
                    [
                        uno_client.Replacement(
                            find=find_text,
                            replace=replace_with,
                        )
                    ],
                )
            except uno_client.UnoSidecarUnavailable as exc:
                return {"error": f"UNO sidecar unavailable: {exc}"}
            except uno_client.UnoSidecarError as exc:
                return {"error": f"UNO sidecar refused the edit: {exc.detail}"}
            except ValueError as exc:
                return {"error": str(exc)}
            if count == 0:
                # No write — caller's find_text wasn't in the document.
                # Return a clear signal rather than silently no-opping.
                return {
                    "error": (
                        f"find_text not found in the document: {find_text!r}. No change made."
                    ),
                    "replacements_count": 0,
                }
            new_etag = persist_new_docx_revision(
                session,
                workspace,
                new_bytes=new_bytes,
                label="agent: replace_text_at",
                actor_id=self._user_id,
                origin_class=ORIGIN_AI_CREATED,
                emitter=emitter_from_invocation(
                    self._invocation_context, fallback_user_id=self._user_id
                ),
                tool_name="document_workspace.agent_edit",
            ).blob_etag
            target_locator = self._locator_for_text_match(workspace, find_text)
            provenance_records = self._record_content_provenance(
                session,
                workspace,
                tool_input=tool_input,
                action="replace_text_at",
                target_locator=target_locator,
                traceability="approximate",
                extra={
                    "blob_etag": str(new_etag),
                    "pending_reextract": True,
                    "replacements_count": count,
                },
            )
            self._emit_agent_edit_event(
                session,
                workspace,
                mode="replace_text_at_uno",
                payload_extra={"blob_etag": str(new_etag), "replacements_count": count},
            )
            session.commit()
            session.refresh(workspace)
            enqueue_reextract(workspace.id)
            result = self._workspace_result(workspace, action="replace_text_at", include_text=True)
            result["replacements_count"] = count
            return provenance_marker(result, records=provenance_records)

    def _native_inspect(self, tool_input: dict) -> dict[str, Any]:
        """Inspect the current DOCX package without flattening it to Markdown."""

        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            if not workspace.blob_key:
                return {"error": "native_inspect requires a docx-backed workspace"}
            try:
                current_bytes = self._load_current_blob(session, workspace)
                summary = _inspect_docx_native(current_bytes)
            except ValueError as exc:
                return {"error": str(exc)}
        return {
            "render_hint": "document_workspace_native_inspect",
            "workspace": {
                "id": str(workspace.id),
                "name": workspace.name,
                "updated_at": workspace.updated_at.isoformat(),
                "format": workspace.format or "docx",
                "size_bytes": workspace.size_bytes,
            },
            **summary,
        }

    def _native_replace(self, tool_input: dict) -> dict[str, Any]:
        """Apply literal replacements directly to the DOCX package.

        This is the high-fidelity template/edit path: it changes text
        nodes in the existing package instead of regenerating the
        document from Markdown, so tables, text boxes, styles, headers,
        relationships, and page settings remain intact.
        """

        replacements = _coerce_native_replacements(tool_input.get("replacements"))
        if isinstance(replacements, dict):
            return replacements
        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            if not workspace.blob_key:
                return {"error": "native_replace requires a docx-backed workspace"}
            workspace = self._branch_owned_workspace(session, workspace)
            blocked = self._uno_lock_guard(workspace.id)
            if blocked:
                return blocked
            try:
                current_bytes = self._load_current_blob(session, workspace)
                new_bytes, counts = _replace_docx_text_nodes(current_bytes, replacements)
            except ValueError as exc:
                return {"error": str(exc)}
            total = sum(counts.values())
            if total == 0:
                return {
                    "error": "native_replace found none of the requested text. No change made.",
                    "replacements_count": 0,
                    "replacement_counts": counts,
                }
            materialized_text = _extract_docx_text_for_cache(new_bytes)
            new_etag = persist_new_docx_revision(
                session,
                workspace,
                new_bytes=new_bytes,
                label="agent: native_replace",
                actor_id=self._user_id,
                origin_class=ORIGIN_AI_CREATED,
                emitter=emitter_from_invocation(
                    self._invocation_context, fallback_user_id=self._user_id
                ),
                tool_name="document_workspace.agent_edit",
            ).blob_etag
            workspace.materialized_text = materialized_text or workspace.materialized_text
            session.add(workspace)
            provenance_records = self._record_content_provenance(
                session,
                workspace,
                tool_input=tool_input,
                action="native_replace",
                target_locator=self._whole_document_locator(),
                traceability="approximate",
                extra={
                    "blob_etag": str(new_etag),
                    "pending_reextract": True,
                    "replacements_count": total,
                    "native_artifact_edit": True,
                },
            )
            self._emit_agent_edit_event(
                session,
                workspace,
                mode="native_replace_docx",
                payload_extra={"blob_etag": str(new_etag), "replacements_count": total},
            )
            session.commit()
            session.refresh(workspace)
            enqueue_reextract(workspace.id)
            result = self._workspace_result(workspace, action="native_replace", include_text=False)
            result["replacements_count"] = total
            result["replacement_counts"] = counts
            result["qa_next_step"] = "Run render_check before treating the document as complete."
            return provenance_marker(result, records=provenance_records)

    def _render_check(self, tool_input: dict) -> dict[str, Any]:
        """Render the current DOCX through LibreOffice/UNO and report status."""

        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            if not workspace.blob_key:
                return {"error": "render_check requires a docx-backed workspace"}
            try:
                current_bytes = self._load_current_blob(session, workspace)
                pdf_bytes = uno_client.convert(current_bytes, to_format="pdf")
            except uno_client.UnoSidecarUnavailable as exc:
                return {"error": f"document renderer unavailable: {exc}"}
            except uno_client.UnoSidecarError as exc:
                return {"error": f"document renderer refused the file: {exc.detail}"}
            except ValueError as exc:
                return {"error": str(exc)}
        page_count = _pdf_page_count(pdf_bytes)
        page_images = _render_pdf_page_images(pdf_bytes)
        return {
            "render_hint": "document_workspace_render_check",
            "workspace": {
                "id": str(workspace.id),
                "name": workspace.name,
                "updated_at": workspace.updated_at.isoformat(),
            },
            "status": "rendered",
            "format": "pdf",
            "page_count": page_count,
            "page_images": page_images,
            "pdf_size_bytes": len(pdf_bytes),
            "download_formats": ["docx", "pdf"],
            "qa_note": (
                "Renderer produced a PDF. The user can open/download the PDF/DOCX; "
                "the agent should continue editing if the rendered output is not acceptable."
            ),
        }

    def _add_inline_comment(self, tool_input: dict) -> dict[str, Any]:
        """Insert an OOXML annotation anchored to a found text span.
        Distinct from ``_add_comment`` (which posts to Lodge's
        workspace-level discussion thread): inline comments live in
        the docx file itself and show up in Collabora's comment
        sidebar; ``add_comment`` lives in asset_comments and is for
        cross-cutting discussion that isn't anchored to a doc range."""
        anchor_text = tool_input.get("anchor_text")
        body = tool_input.get("body")
        if not isinstance(anchor_text, str) or not anchor_text:
            return {"error": "anchor_text is required (non-empty string)"}
        if not isinstance(body, str) or not body:
            return {"error": "body is required (non-empty string)"}
        workspace_id = self._workspace_id_from_input(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            workspace = visible_scoped_row_or_none(session, DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            if not workspace.blob_key:
                return {
                    "error": (
                        "add_inline_comment requires a docx-backed workspace. "
                        "For BlockNote workspaces, use add_comment to post "
                        "to the workspace-level discussion thread."
                    )
                }
            workspace = self._branch_owned_workspace(session, workspace)
            blocked = self._uno_lock_guard(workspace.id)
            if blocked:
                return blocked
            try:
                current_bytes = self._load_current_blob(session, workspace)
                author = self._user.display_name or self._user.email or "Lodge Agent"
                new_bytes = uno_client.insert_comment(
                    current_bytes,
                    anchor_find=anchor_text,
                    body=body,
                    author=author,
                )
            except uno_client.UnoSidecarUnavailable as exc:
                return {"error": f"UNO sidecar unavailable: {exc}"}
            except uno_client.UnoSidecarError as exc:
                if exc.status == 404:
                    return {
                        "error": (
                            f"anchor_text not found in the document: "
                            f"{anchor_text!r}. No comment inserted."
                        )
                    }
                return {"error": f"UNO sidecar refused the comment: {exc.detail}"}
            except ValueError as exc:
                return {"error": str(exc)}
            new_etag = persist_new_docx_revision(
                session,
                workspace,
                new_bytes=new_bytes,
                label="agent: add_inline_comment",
                actor_id=self._user_id,
                origin_class=ORIGIN_AI_CREATED,
                emitter=emitter_from_invocation(
                    self._invocation_context, fallback_user_id=self._user_id
                ),
                tool_name="document_workspace.agent_edit",
            ).blob_etag
            target_locator = self._locator_for_text_match(workspace, anchor_text)
            provenance_records = self._record_content_provenance(
                session,
                workspace,
                tool_input=tool_input,
                action="add_inline_comment",
                target_locator=target_locator,
                traceability="approximate",
                extra={"blob_etag": str(new_etag), "pending_reextract": True},
            )
            self._emit_agent_edit_event(
                session,
                workspace,
                mode="add_inline_comment_uno",
                payload_extra={"blob_etag": str(new_etag), "anchor": anchor_text[:80]},
            )
            session.commit()
            session.refresh(workspace)
            enqueue_reextract(workspace.id)
            return provenance_marker(
                self._workspace_result(workspace, action="add_inline_comment"),
                records=provenance_records,
            )
