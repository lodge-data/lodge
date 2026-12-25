from __future__ import annotations

import uuid
from io import BytesIO

import pytest
from sqlmodel import Session, select

from backend.core.agent.document_workspace.tool import DocumentWorkspaceControlTool
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.assets.versions import AssetVersion
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.compliance.export_controls import ExportControls, set_export_controls
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = pytest.mark.unit


def _document(session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        title="Interview transcript",
        source_path="interviews/a.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
        chunk_count=2,
    )
    session.add(doc)
    session.flush()
    session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=0,
            content="First paragraph.",
            token_count=2,
        )
    )
    session.add(
        DocumentChunk(
            document_id=doc.id,
            chunk_index=1,
            content="Second paragraph.",
            token_count=2,
        )
    )
    session.commit()
    session.refresh(doc)
    return doc


@pytest.fixture
def tool(session_factory, project: Project, admin_user: User) -> DocumentWorkspaceControlTool:
    auth_user = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=admin_user.is_admin,
    )
    return DocumentWorkspaceControlTool(
        session_factory,
        project.id,
        admin_user.id,
        auth_user,
    )


@pytest.mark.asyncio
async def test_read_text_accepts_source_document_context(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)

    result = await tool.execute(
        {
            "action": "read_text",
            "source_document_id": str(doc.id),
        }
    )

    assert result["render_hint"] == "document_source_text"
    assert result["document"]["id"] == str(doc.id)
    assert result["materialized_text"] == "First paragraph.\n\nSecond paragraph."


@pytest.mark.asyncio
async def test_read_text_extracts_blob_backed_docx_without_chunks(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docx import Document as DocxDocument

    docx = DocxDocument()
    docx.add_heading("Weekly audit report", level=1)
    docx.add_paragraph("Template section: Findings and evidence.")
    buffer = BytesIO()
    docx.save(buffer)

    class Storage:
        def get(self, key: str) -> bytes:
            assert key == "documents/template.bin"
            return buffer.getvalue()

    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: Storage(),
    )
    doc = Document(
        id=uuid.uuid4(),
        title="audit_template.docx",
        source_path="uploads/audit_template.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        project_id=project.id,
        processing_status="pending_embedding",
        processing_error="Embedding provider not configured",
        chunk_count=0,
        original_blob_key="documents/template.bin",
    )
    db_session.add(doc)
    db_session.commit()

    result = await tool.execute(
        {
            "action": "read_text",
            "source_document_id": str(doc.id),
        }
    )

    assert result["render_hint"] == "document_source_text"
    assert "Weekly audit report" in result["materialized_text"]
    assert "Findings and evidence" in result["materialized_text"]


@pytest.mark.asyncio
async def test_read_text_reports_blob_failure_without_fake_empty_text(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = Document(
        id=uuid.uuid4(),
        title="Missing blob",
        source_path="documents/missing.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
        chunk_count=0,
        original_blob_key="documents/missing.txt",
    )
    db_session.add(doc)
    db_session.commit()

    class Storage:
        def get(self, key: str) -> bytes:
            assert key == "documents/missing.txt"
            raise FileNotFoundError(key)

    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: Storage(),
    )

    result = await tool.execute(
        {
            "action": "read_text",
            "source_document_id": str(doc.id),
        }
    )

    assert result == {"error": "source document blob could not be read"}


@pytest.mark.asyncio
async def test_create_from_document_opens_workspace_and_records_lineage(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    doc = _document(db_session, project)

    result = await tool.execute(
        {
            "action": "create_from_document",
            "source_document_id": str(doc.id),
        }
    )

    assert result["render_hint"] == "document_workspace_command"
    assert result["command"]["open_workspace"] == "document_workspace"
    assert result["workspace"]["source_document_id"] == str(doc.id)

    workspace = db_session.get(
        DocumentWorkspace,
        uuid.UUID(result["command"]["workspace_id"]),
    )
    assert workspace is not None
    assert workspace.materialized_text == "First paragraph.\n\nSecond paragraph."

    edge = db_session.scalars(select(AssetEdge)).one()
    assert edge.upstream_kind == AssetKind.DOCUMENT.value
    assert edge.upstream_id == doc.id
    assert edge.downstream_kind == AssetKind.DOCUMENT_WORKSPACE.value
    assert edge.downstream_id == workspace.id


@pytest.mark.asyncio
async def test_create_from_document_falls_back_when_source_has_no_chunks(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    """OpenAlex (and any failed PDF run) leaves Document rows with
    chunk_count=0. Without a fallback, the agent's create_from_document
    spins up a workspace whose materialized_text is the empty string,
    which renders as a blank editor — looks broken to the user.
    Regression: a 0-chunk source must seed the workspace with a title +
    placeholder so the editor opens to something usable."""
    doc = Document(
        id=uuid.uuid4(),
        title="OpenAlex paper",
        source_path="openalex/W123.json",
        mime_type="application/json",
        project_id=project.id,
        processing_status="complete",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)

    result = await tool.execute(
        {
            "action": "create_from_document",
            "source_document_id": str(doc.id),
        }
    )

    workspace = db_session.get(
        DocumentWorkspace,
        uuid.UUID(result["command"]["workspace_id"]),
    )
    assert workspace is not None
    assert workspace.materialized_text != ""
    assert "OpenAlex paper" in workspace.materialized_text


@pytest.mark.asyncio
async def test_export_controls_block_uncleared_agent_document_workspace_access(
    session_factory,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
        )
    )
    set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
    db_session.commit()
    auth_user = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        is_admin=False,
    )
    restricted_tool = DocumentWorkspaceControlTool(
        session_factory,
        project.id,
        normal_user.id,
        auth_user,
    )

    result = await restricted_tool.execute({"action": "list"})

    assert result == {"error": "Access denied by export controls"}


@pytest.mark.asyncio
async def test_checkpoint_version(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    workspace = DocumentWorkspace(
        project_id=project.id,
        name="Draft memo",
        materialized_text="old",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)

    checkpoint = await tool.execute(
        {
            "action": "checkpoint",
            "workspace_id": str(workspace.id),
            "label": "agent draft",
        }
    )
    assert checkpoint["version"]["version_number"] == 1
    version = db_session.scalars(select(AssetVersion)).one()
    assert version.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value
    assert version.label == "agent draft"
