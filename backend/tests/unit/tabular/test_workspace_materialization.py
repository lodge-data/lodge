"""Workspace materialization contract tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ingestion.partition_types import Chunk, Element, PartitionResult
from backend.core.workspace_materialization import materialize_workspace
from backend.core.workspace_materialization.document_workspace import (
    DocumentWorkspaceMaterializationError,
)
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend, project_storage_scope

pytestmark = pytest.mark.unit


def _partition_result() -> PartitionResult:
    return PartitionResult(
        elements=[
            Element(
                element_id="el-1",
                index=0,
                element_type="NarrativeText",
                text="Fractional CFO healthcare Chicago.",
                text_as_html=None,
                parent_element_id=None,
                section_path=[],
                page_number=None,
                metadata_json={},
            )
        ],
        chunks=[
            Chunk(
                text="Fractional CFO healthcare Chicago.",
                index=0,
                token_count=6,
                metadata_json={"chunking_strategy": "test"},
            )
        ],
        metadata_json={"structure_summary": {"elements": 1}},
    )


def test_document_workspace_materializes_new_document_with_lineage_and_event(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.core.workspace_materialization.document_workspace.partition_workspace_text",
        lambda _text, _title: _partition_result(),
    )
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Consulting contacts memo",
        materialized_text="Fractional CFO healthcare Chicago.",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)

    result = materialize_workspace(
        db_session,
        workspace_kind="document_workspace",
        workspace_id=workspace.id,
        actor_id=admin_user.id,
        target_asset_kind=AssetKind.DOCUMENT,
        options={"title": "Network memo"},
    )
    db_session.commit()

    assert result.asset_kind == AssetKind.DOCUMENT
    assert result.target_mode == "create_asset"
    assert result.workspace_version_id is not None
    document = db_session.get(Document, result.asset_id)
    assert document is not None
    assert document.title == "Network memo"
    assert document.project_id == project.id
    assert document.chunk_count == 1
    chunk = db_session.exec(
        select(DocumentChunk).where(col(DocumentChunk.document_id) == document.id)
    ).one()
    assert chunk.metadata_json["workspace_id"] == str(workspace.id)
    edge = db_session.exec(
        select(AssetEdge)
        .where(AssetEdge.upstream_kind == AssetKind.DOCUMENT_WORKSPACE.value)
        .where(AssetEdge.upstream_id == workspace.id)
        .where(AssetEdge.downstream_kind == AssetKind.DOCUMENT.value)
        .where(AssetEdge.downstream_id == document.id)
    ).one()
    assert edge.edge_type == "produces"
    assert edge.downstream_locator == {"workspace_path": "document"}
    materialization = db_session.get(AssetMaterialization, result.materialization_id)
    assert materialization is not None
    event = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.verb == "document.chunks.materialized")
        .where(DomainEvent.asset_id == document.id)
    ).one()
    assert event.payload["source_workspace_id"] == str(workspace.id)


@pytest.mark.parametrize("extracted", [{"text": "Fresh saved document text"}, None, {"text": None}])
def test_document_workspace_materialization_preserves_docx_original_blob(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    extracted,
) -> None:
    partitioned_text = []
    monkeypatch.setattr(
        "backend.core.workspace_materialization.document_workspace.partition_workspace_text",
        lambda text, _title: (partitioned_text.append(text), _partition_result())[1],
    )
    monkeypatch.setattr(
        "backend.core.workspace_materialization.document_workspace.extract_text",
        lambda _data: extracted,
    )
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    monkeypatch.setattr(
        "backend.core.workspace_materialization.document_workspace.get_object_storage",
        lambda: storage,
    )
    docx_bytes = b"PK\x03\x04fake-docx"
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Audit report.docx",
        materialized_text="Fractional CFO healthcare Chicago.",
        blob_key=f"document-workspaces/{uuid.uuid4()}/v1.docx",
        format="docx",
        size_bytes=len(docx_bytes),
        created_by=admin_user.id,
    )
    with project_storage_scope(workspace.tenant_id, workspace.project_id):
        storage.put(
            workspace.blob_key,
            docx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    db_session.add(workspace)
    db_session.commit()

    if not isinstance(extracted, dict) or not isinstance(extracted.get("text"), str):
        with pytest.raises(DocumentWorkspaceMaterializationError, match="returned no text"):
            materialize_workspace(
                db_session,
                workspace_kind="document_workspace",
                workspace_id=workspace.id,
                actor_id=admin_user.id,
                target_asset_kind=AssetKind.DOCUMENT,
            )
        assert (
            db_session.exec(select(Document).where(Document.project_id == project.id)).all() == []
        )
        return

    result = materialize_workspace(
        db_session,
        workspace_kind="document_workspace",
        workspace_id=workspace.id,
        actor_id=admin_user.id,
        target_asset_kind=AssetKind.DOCUMENT,
        options={"title": "Audit report.docx"},
    )
    db_session.commit()

    document = db_session.get(Document, result.asset_id)
    assert document is not None
    assert document.mime_type == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert document.original_blob_key == f"documents/{document.id}/original.docx"
    with project_storage_scope(workspace.tenant_id, workspace.project_id):
        assert storage.get(document.original_blob_key) == docx_bytes
    assert partitioned_text == ["Fresh saved document text"]
    assert document.chunk_count == 1


def test_document_workspace_materialization_rejects_target_asset_id(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft",
        materialized_text="Small note",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()

    with pytest.raises(DocumentWorkspaceMaterializationError):
        materialize_workspace(
            db_session,
            workspace_kind="document_workspace",
            workspace_id=workspace.id,
            actor_id=admin_user.id,
            target_asset_kind=AssetKind.DOCUMENT,
            target_asset_id=uuid.uuid4(),
        )


def test_document_workspace_materialization_rejects_unknown_downstream_policy(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft",
        materialized_text="Small note",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()

    with pytest.raises(DocumentWorkspaceMaterializationError):
        materialize_workspace(
            db_session,
            workspace_kind="document_workspace",
            workspace_id=workspace.id,
            actor_id=admin_user.id,
            target_asset_kind=AssetKind.DOCUMENT,
            options={"downstream_policy": "typo"},
        )
