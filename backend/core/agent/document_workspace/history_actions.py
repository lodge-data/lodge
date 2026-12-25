"""Read, version, and comment actions for document workspace agent control."""

# mypy: disable-error-code=attr-defined

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.document_workspace.history_source_text import (
    _extract_source_blob_text,
)
from backend.core.agent.provenance import provenance_marker
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_document_consent_active,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.assets.versions import AssetVersion
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.comments.service import (
    CommentAccessDeniedError,
    CommentNotFoundError,
    InvalidCommentError,
)
from backend.modules.comments.service import delete_comment as delete_comment_service
from backend.modules.comments.service import list_asset_comments as list_asset_comments_service
from backend.modules.comments.service import post_comment as post_comment_service
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.versions import (
    build_document_workspace_snapshot,
    create_version,
    restore_document_workspace_content,
)

__all__ = [
    "DocumentWorkspaceHistoryCommentActionsMixin",
    "_extract_source_blob_text",
]


class DocumentWorkspaceHistoryCommentActionsMixin:
    def _checkpoint(self, tool_input: dict) -> dict[str, Any]:
        workspace_id = self._workspace_id_from_input(tool_input)
        label = tool_input.get("label")
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            workspace = session.get(DocumentWorkspace, workspace_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            version = create_version(
                session,
                AssetKind.DOCUMENT_WORKSPACE,
                workspace.id,
                build_document_workspace_snapshot(workspace),
                label=label if isinstance(label, str) and label.strip() else None,
                actor_id=self._user_id,
                tenant_id=workspace.tenant_id,
            )
            publish_and_persist(
                session,
                build_domain_event(
                    verb="document_workspace.agent_checkpoint",
                    asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                    asset_id=workspace.id,
                    project_id=self._project_id,
                    actor_id=self._user_id,
                    payload={
                        "version_id": str(version.id),
                        "version_number": version.version_number,
                    },
                ),
            )
            provenance_records = self._record_action_provenance(
                session,
                workspace,
                action="checkpoint",
                target_locator=self._whole_document_locator(),
                extra={"version_id": str(version.id), "version_number": version.version_number},
            )
            session.commit()
            return provenance_marker(
                {
                    **self._workspace_result(workspace, action="checkpoint"),
                    "version": {
                        "id": str(version.id),
                        "version_number": version.version_number,
                        "label": version.label,
                    },
                },
                records=provenance_records,
            )

    def _restore(self, tool_input: dict) -> dict[str, Any]:
        raw_version_id = tool_input.get("version_id")
        if not raw_version_id:
            return {"error": "version_id is required"}
        version_id = uuid.UUID(str(raw_version_id))
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            version = session.get(AssetVersion, version_id)
            if version is None or version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value:
                return {"error": "Document workspace version not found"}
            workspace = session.get(DocumentWorkspace, version.asset_id)
            if workspace is None or workspace.project_id != self._project_id:
                return {"error": "Document workspace not found"}
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            restored = restore_document_workspace_content(
                session,
                version_id,
                actor_id=self._user_id,
            )
            provenance_records = self._record_action_provenance(
                session,
                restored,
                action="restore",
                target_locator=self._whole_document_locator(),
                origin_class="asset_derived",
                mark_type="asset",
                traceability="whole_asset",
                extra={"version_id": str(version_id)},
            )
            session.commit()
            return provenance_marker(
                self._workspace_result(restored, action="restore", include_text=True),
                records=provenance_records,
            )

    def _list_versions(self, tool_input: dict) -> dict[str, Any]:
        """Return the version history of a document workspace.

        Lightweight — omits the snapshot blob so the agent gets a
        scrollable timeline without dumping every materialized_text
        on every call. Combine with read_version to fetch the body
        for one specific entry.
        """
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
            workspace = self._load_workspace(tool_input)
            rows = session.scalars(
                select(AssetVersion)
                .where(
                    AssetVersion.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value,
                    AssetVersion.asset_id == workspace.id,
                )
                .order_by(col(AssetVersion.version_number).desc())
                .limit(100)
            ).all()
            return {
                "render_hint": "document_workspace_versions",
                "workspace": {
                    "id": str(workspace.id),
                    "name": workspace.name,
                },
                "versions": [
                    {
                        "id": str(row.id),
                        "version_number": row.version_number,
                        "label": row.label,
                        "created_at": row.created_at.isoformat(),
                    }
                    for row in rows
                ],
            }

    def _read_version(self, tool_input: dict) -> dict[str, Any]:
        """Return the materialized text from a frozen snapshot.

        Snapshots aren't indexed in pgvector or OpenSearch
        (PR document-workspaces/indexing keeps the search index
        scoped to the live working copy), so this is the only way
        the agent can reach historical content. Use sparingly —
        when the user asks "show me how this read in v3" rather
        than for general retrieval.
        """
        raw_version_id = tool_input.get("version_id")
        if not raw_version_id:
            return {"error": "version_id is required"}
        try:
            version_id = uuid.UUID(str(raw_version_id))
        except ValueError:
            return {"error": "version_id is not a valid UUID"}
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            version = session.get(AssetVersion, version_id)
            if version is None or version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value:
                return {"error": "Document workspace version not found"}
            workspace = session.get(DocumentWorkspace, version.asset_id)
            if workspace is None or workspace.project_id != self._project_id:
                # Cross-project version_id — same response as truly
                # missing so the agent can't enumerate other projects'
                # version ids by guessing.
                return {"error": "Document workspace version not found"}
            # Consent / IRB / export-control gates: a frozen snapshot
            # holds the same regulated content as the live copy, so
            # the same gates apply. Without these, an agent could
            # reach the body of a doc whose consent was revoked
            # mid-session by asking for a pre-revocation snapshot.
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if workspace.source_document_id is not None:
                verify_document_consent_active(session, workspace.source_document_id)
            snapshot = version.snapshot or {}
            return {
                "render_hint": "document_workspace_version_text",
                "workspace": {
                    "id": str(workspace.id),
                    "name": workspace.name,
                },
                "version": {
                    "id": str(version.id),
                    "version_number": version.version_number,
                    "label": version.label,
                    "created_at": version.created_at.isoformat(),
                },
                "materialized_text": snapshot.get("materialized_text") or "",
            }

    def _read_text(self, tool_input: dict) -> dict[str, Any]:
        """Return the workspace's current ``materialized_text`` without
        opening the pane. Useful when the agent needs to inspect /
        summarize / quote the live content without committing to a
        UI surface change."""
        if not tool_input.get("workspace_id") and tool_input.get("source_document_id"):
            return self._read_source_document_text(tool_input)
        workspace = self._load_workspace(tool_input)
        return {
            "render_hint": "document_workspace_text",
            "workspace": {
                "id": str(workspace.id),
                "name": workspace.name,
                "updated_at": workspace.updated_at.isoformat(),
            },
            "materialized_text": workspace.materialized_text or "",
        }

    def _read_source_document_text(self, tool_input: dict) -> dict[str, Any]:
        try:
            source_document_id = uuid.UUID(str(tool_input.get("source_document_id")))
        except (TypeError, ValueError):
            return {"error": "source_document_id is not a valid UUID"}
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            source = session.get(Document, source_document_id)
            if source is None or source.project_id != self._project_id:
                return {"error": "Source document not found"}
            verify_document_consent_active(session, source.id)
            chunks = session.exec(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == source.id)
                .order_by(col(DocumentChunk.chunk_index).asc())
            ).all()
            materialized_text = "\n\n".join(chunk.content for chunk in chunks)
            if not materialized_text and source.original_blob_key:
                try:
                    materialized_text = _extract_source_blob_text(source)
                except RuntimeError as exc:
                    return {"error": str(exc)}
                if not materialized_text:
                    return {"error": "source document text is unavailable"}
        return {
            "render_hint": "document_source_text",
            "document": {
                "id": str(source.id),
                "title": source.title,
                "mime_type": source.mime_type,
                "chunk_count": len(chunks),
                "processing_status": source.processing_status,
                "has_original_blob": bool(source.original_blob_key),
            },
            "materialized_text": materialized_text,
        }

    def _add_comment(self, tool_input: dict) -> dict[str, Any]:
        """Post a comment (or reply) on the document workspace.

        ``parent_id`` makes it a reply on an existing top-level
        thread. Depth is capped at 1 by the service layer — replies
        to replies surface as InvalidCommentError, returned to the
        agent as a clean error message.
        """
        body = tool_input.get("body")
        if not isinstance(body, str):
            return {"error": "body is required (string)"}
        workspace = self._load_workspace(tool_input)
        raw_parent = tool_input.get("parent_id")
        parent_id: uuid.UUID | None = None
        if raw_parent:
            try:
                parent_id = uuid.UUID(str(raw_parent))
            except ValueError:
                return {"error": "parent_id is not a valid UUID"}
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            try:
                comment = post_comment_service(
                    session,
                    author_id=self._user_id,
                    asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                    asset_id=workspace.id,
                    body=body,
                    tenant_id=workspace.tenant_id,
                    parent_id=parent_id,
                )
                provenance_records = self._record_content_provenance(
                    session,
                    workspace,
                    tool_input=tool_input,
                    action="add_comment",
                    target_locator=self._whole_document_locator(),
                    traceability="whole_asset",
                    extra={"comment_id": str(comment.id)},
                )
                session.commit()
            except InvalidCommentError as exc:
                session.rollback()
                return {"error": str(exc)}
            session.refresh(comment)
            return provenance_marker(
                {
                    "render_hint": "document_workspace_comment",
                    "workspace": {
                        "id": str(workspace.id),
                        "name": workspace.name,
                    },
                    "comment": {
                        "id": str(comment.id),
                        "author_id": str(comment.author_id),
                        "body": comment.body,
                        "parent_id": (str(comment.parent_id) if comment.parent_id else None),
                        "created_at": comment.created_at.isoformat(),
                    },
                },
                records=provenance_records,
            )

    def _list_comments(self, tool_input: dict) -> dict[str, Any]:
        """List comments on the workspace. Newest top-level threads
        first, with each thread's replies grouped underneath."""
        workspace = self._load_workspace(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
            comments = list_asset_comments_service(
                session,
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=workspace.id,
                limit=200,
                offset=0,
            )
            return {
                "render_hint": "document_workspace_comment_list",
                "workspace": {
                    "id": str(workspace.id),
                    "name": workspace.name,
                },
                "comments": [
                    {
                        "id": str(c.id),
                        "author_id": str(c.author_id),
                        "body": c.body or "",
                        "parent_id": str(c.parent_id) if c.parent_id else None,
                        "created_at": c.created_at.isoformat(),
                        "edited_at": (c.edited_at.isoformat() if c.edited_at else None),
                        "deleted_at": (c.deleted_at.isoformat() if c.deleted_at else None),
                    }
                    for c in comments
                ],
            }

    def _delete_comment(self, tool_input: dict) -> dict[str, Any]:
        """Soft-delete a comment by id. Service layer enforces
        author-or-admin; non-author non-admin requests return a clean
        error rather than 403."""
        raw_id = tool_input.get("comment_id")
        if not raw_id:
            return {"error": "comment_id is required"}
        try:
            comment_id = uuid.UUID(str(raw_id))
        except ValueError:
            return {"error": "comment_id is not a valid UUID"}
        from backend.models.assets.comments import AssetComment

        # Resolve the comment to a document workspace this tool can see before
        # deleting anything. The service authorizes author-or-admin only, so a
        # bare id reached the author's comments on any asset in any project.
        with self._session_factory() as session:
            comment_row = session.get(AssetComment, comment_id)
            workspace_id = (
                comment_row.asset_id
                if comment_row is not None
                and comment_row.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value
                else None
            )
        if workspace_id is None:
            return {"error": "Comment not found"}
        try:
            self._load_workspace({"workspace_id": str(workspace_id)})
        except ValueError:
            return {"error": "Comment not found"}
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            try:
                delete_comment_service(
                    session,
                    comment_id=comment_id,
                    actor_id=self._user_id,
                    actor_is_admin=bool(getattr(self._user, "is_admin", False)),
                )
                provenance_records = 0
                workspace = session.get(DocumentWorkspace, workspace_id)
                if workspace is not None:
                    provenance_records = self._record_action_provenance(
                        session,
                        workspace,
                        action="delete_comment",
                        target_locator=self._whole_document_locator(),
                        extra={"comment_id": str(comment_id)},
                    )
                session.commit()
            except CommentNotFoundError:
                return {"error": "Comment not found"}
            except CommentAccessDeniedError:
                return {"error": "Not allowed to delete this comment"}
            return provenance_marker(
                {
                    "render_hint": "document_workspace_comment_deleted",
                    "comment_id": str(comment_id),
                },
                records=provenance_records,
            )
