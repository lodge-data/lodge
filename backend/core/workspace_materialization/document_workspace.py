"""Document-workspace materializers."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ingestion.workspace_text_partition import partition_workspace_text
from backend.core.registry import (
    WorkspaceMaterializationRequest,
    WorkspaceMaterializationResult,
)
from backend.core.wopi.uno_client import extract_text
from backend.models.documents.documents import (
    Document,
    DocumentChunk,
    DocumentElement,
    document_parent_tenant_id,
)
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICIES,
    DOWNSTREAM_POLICY_IMMEDIATE,
)
from backend.modules.assets import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.lineage import record_edge, record_materialization
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.versions import (
    AssetVersionNotFoundError,
    build_document_workspace_snapshot,
    create_version,
    get_version,
)

_SOURCE = "document_workspace_materialize"
_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_ODT_CONTENT_TYPE = "application/vnd.oasis.opendocument.text"
_MAX_DOCUMENT_TITLE_LENGTH = 1024


class DocumentWorkspaceMaterializationError(ValueError):
    """Raised when a document workspace cannot be materialized."""


def _option_text(options: Mapping[str, Any], key: str, *, max_length: int) -> str | None:
    raw = options.get(key)
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if len(text) > max_length:
        raise DocumentWorkspaceMaterializationError(
            f"{key} must be {max_length} characters or fewer"
        )
    return text


def _bounded_fallback_title(value: Any) -> str:
    title = str(value or "").strip()
    if not title:
        title = "Untitled document"
    return title[:_MAX_DOCUMENT_TITLE_LENGTH]


def _workspace_snapshot_text(snapshot: Mapping[str, Any]) -> str:
    raw = snapshot.get("materialized_text")
    if raw is None:
        return ""
    return str(raw)


def _downstream_policy(options: Mapping[str, Any]) -> str:
    raw = options.get("downstream_policy")
    if raw is None:
        return DOWNSTREAM_POLICY_IMMEDIATE
    policy = str(raw)
    if policy not in DOWNSTREAM_POLICIES:
        raise DocumentWorkspaceMaterializationError(
            f"downstream_policy must be one of: {sorted(DOWNSTREAM_POLICIES)}"
        )
    return policy


def _resolve_snapshot(
    session: Session,
    workspace: DocumentWorkspace,
    request: WorkspaceMaterializationRequest,
) -> tuple[uuid.UUID, Mapping[str, Any]]:
    if request.workspace_version_id is not None:
        try:
            version = get_version(session, request.workspace_version_id)
        except AssetVersionNotFoundError as exc:
            raise DocumentWorkspaceMaterializationError("Workspace version not found") from exc
        if (
            version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value
            or version.asset_id != workspace.id
        ):
            raise DocumentWorkspaceMaterializationError("Workspace version not found")
        return version.id, version.snapshot

    version = create_version(
        session,
        AssetKind.DOCUMENT_WORKSPACE,
        workspace.id,
        build_document_workspace_snapshot(workspace),
        label="materialize",
        actor_id=request.actor_id,
        tenant_id=workspace.tenant_id,
    )
    return version.id, version.snapshot


def materialize_document_workspace(
    session: Session,
    request: WorkspaceMaterializationRequest,
) -> WorkspaceMaterializationResult:
    """Materialize a document workspace into a first-class Document."""

    if request.target_asset_kind != AssetKind.DOCUMENT:
        raise DocumentWorkspaceMaterializationError(
            "Document workspace can only materialize documents"
        )
    if request.target_mode != "create_asset":
        raise DocumentWorkspaceMaterializationError(
            "Document workspace materialization supports only create_asset"
        )
    if request.target_asset_id is not None:
        raise DocumentWorkspaceMaterializationError(
            "create_asset materialization must not include target_asset_id"
        )

    workspace = session.get(DocumentWorkspace, request.workspace_id)
    if workspace is None or workspace.archived_at is not None:
        raise DocumentWorkspaceMaterializationError("Document workspace not found")

    workspace_version_id, snapshot = _resolve_snapshot(session, workspace, request)
    title = _option_text(
        request.options, "title", max_length=_MAX_DOCUMENT_TITLE_LENGTH
    ) or _bounded_fallback_title(snapshot.get("name") or workspace.name)
    source_path = f"document-workspace:{workspace.id}/versions/{workspace_version_id}"
    text = _workspace_snapshot_text(snapshot)
    downstream_policy = _downstream_policy(request.options)
    blob_payload = _workspace_original_blob(workspace, snapshot)
    if blob_payload is not None:
        extracted = extract_text(blob_payload["bytes"])
        if not isinstance(extracted, dict) or not isinstance(extracted.get("text"), str):
            raise DocumentWorkspaceMaterializationError("Document text extraction returned no text")
        text = extracted["text"]
    content_hash = hashlib.sha256(
        blob_payload["bytes"] if blob_payload is not None else text.encode("utf-8")
    ).hexdigest()
    metadata = {
        "source": _SOURCE,
        "source_workspace_id": str(workspace.id),
        "source_workspace_version_id": str(workspace_version_id),
        "source_document_id": str(workspace.source_document_id)
        if workspace.source_document_id
        else None,
        "target_mode": request.target_mode,
        "source_workspace_format": workspace.format,
    }

    document = Document(
        tenant_id=workspace.tenant_id,
        title=title,
        source_path=source_path,
        mime_type=blob_payload["mime_type"] if blob_payload is not None else "text/plain",
        project_id=workspace.project_id,
        extra_metadata=metadata,
        content_hash=content_hash,
        processing_status="complete",
        processing_error=None,
        kind="text",
        source_document_id=workspace.source_document_id,
    )
    if blob_payload is not None:
        document.original_blob_key = _document_original_blob_key(
            document.id,
            blob_payload["extension"],
        )
        with project_storage_scope(workspace.tenant_id, workspace.project_id):
            get_object_storage().put(
                document.original_blob_key,
                blob_payload["bytes"],
                content_type=blob_payload["mime_type"],
            )
    session.add(document)
    session.flush()

    partitioned = partition_workspace_text(text, title)
    tenant_id = document_parent_tenant_id(session, document)
    for element in partitioned.elements:
        session.add(
            DocumentElement(
                document_id=document.id,
                element_index=element.index,
                element_id=element.element_id,
                element_type=element.element_type,
                text=element.text,
                text_as_html=element.text_as_html,
                parent_element_id=element.parent_element_id,
                section_path=element.section_path,
                page_number=element.page_number,
                metadata_json={
                    **element.metadata_json,
                    "source": _SOURCE,
                    "workspace_id": str(workspace.id),
                    "workspace_version_id": str(workspace_version_id),
                },
                tenant_id=tenant_id,
            )
        )
    for chunk in partitioned.chunks:
        session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=chunk.index,
                content=chunk.text,
                token_count=chunk.token_count,
                metadata_json={
                    **chunk.metadata_json,
                    "source": _SOURCE,
                    "workspace_id": str(workspace.id),
                    "workspace_version_id": str(workspace_version_id),
                },
                tenant_id=tenant_id,
            )
        )
    document.chunk_count = len(partitioned.chunks)
    document.extra_metadata = {
        **metadata,
        "structure": partitioned.metadata_json.get("structure_summary", {}),
    }
    session.add(document)
    session.flush()

    record_edge(
        session,
        upstream_kind=AssetKind.DOCUMENT_WORKSPACE,
        upstream_id=workspace.id,
        downstream_kind=AssetKind.DOCUMENT,
        downstream_id=document.id,
        edge_type="produces",
        edge_metadata=metadata,
        downstream_locator={"workspace_path": "document"},
        created_by=request.actor_id,
        tenant_id=workspace.tenant_id,
    )
    if workspace.source_document_id is not None:
        record_edge(
            session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=workspace.source_document_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=document.id,
            edge_type="edited_from",
            edge_metadata={
                "source": _SOURCE,
                "via_workspace_id": str(workspace.id),
                "via_workspace_version_id": str(workspace_version_id),
            },
            created_by=request.actor_id,
            tenant_id=workspace.tenant_id,
        )

    materialization = record_materialization(
        session,
        asset_kind=AssetKind.DOCUMENT,
        asset_id=document.id,
        metadata=build_materialization_event_payload(
            base={
                **metadata,
                "chunk_count": document.chunk_count,
                "character_count": len(text),
            },
            producer_kind="workspace",
            producer_id=workspace.id,
            materialization_role="workspace_to_document",
            target_asset_kind=AssetKind.DOCUMENT,
            target_asset_id=document.id,
            target_mode=request.target_mode,
            workspace_version_id=workspace_version_id,
            source_asset_kind=AssetKind.DOCUMENT_WORKSPACE,
            source_asset_id=workspace.id,
            output_locator={"workspace_path": "document"},
            downstream_policy=downstream_policy,
        ),
        tenant_id=workspace.tenant_id,
        project_id=workspace.project_id,
    )
    event = build_domain_event(
        actor_id=request.actor_id,
        verb="document.chunks.materialized",
        asset_kind=AssetKind.DOCUMENT.value,
        asset_id=document.id,
        project_id=workspace.project_id,
        tenant_id=workspace.tenant_id,
        payload=build_materialization_event_payload(
            base={
                **metadata,
                "chunk_count": document.chunk_count,
            },
            producer_kind="workspace",
            producer_id=workspace.id,
            materialization_role="workspace_to_document",
            target_asset_kind=AssetKind.DOCUMENT,
            target_asset_id=document.id,
            target_mode=request.target_mode,
            workspace_version_id=workspace_version_id,
            materialization_id=materialization.id,
            source_asset_kind=AssetKind.DOCUMENT_WORKSPACE,
            source_asset_id=workspace.id,
            output_locator={"workspace_path": "document"},
            downstream_policy=downstream_policy,
        ),
    )
    publish_and_persist(session, event)
    session.flush()
    return WorkspaceMaterializationResult(
        asset_kind=AssetKind.DOCUMENT,
        asset_id=document.id,
        target_mode=request.target_mode,
        workspace_version_id=workspace_version_id,
        materialization_id=materialization.id,
        event_id=event.id,
        metadata={
            "chunk_count": document.chunk_count,
            "character_count": len(text),
            "source_workspace_id": str(workspace.id),
        },
    )


def _workspace_original_blob(
    workspace: DocumentWorkspace, snapshot: Mapping[str, Any]
) -> dict[str, Any] | None:
    blob_key = snapshot.get("blob_key")
    if not blob_key:
        return None
    raw_format = (snapshot.get("format") or "docx").strip().lower()
    if raw_format == "odt":
        extension = "odt"
        mime_type = _ODT_CONTENT_TYPE
    else:
        extension = "docx"
        mime_type = _DOCX_CONTENT_TYPE
    with project_storage_scope(workspace.tenant_id, workspace.project_id):
        blob_bytes = get_object_storage().get(blob_key)
    return {
        "bytes": blob_bytes,
        "extension": extension,
        "mime_type": mime_type,
    }


def _document_original_blob_key(document_id: uuid.UUID, extension: str) -> str:
    safe_extension = "odt" if extension == "odt" else "docx"
    return f"documents/{document_id}/original.{safe_extension}"


def materializer_factory():
    return materialize_document_workspace


__all__ = [
    "DocumentWorkspaceMaterializationError",
    "materialize_document_workspace",
    "materializer_factory",
]
