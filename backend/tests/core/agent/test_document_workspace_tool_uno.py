"""Tests for the UNO-routed paths in DocumentWorkspaceControlTool.

These cover the iter-5 additions: ``_edit_text`` branching on
``workspace.blob_key``, the WOPI lock guard, and the two new actions
(``replace_text_at`` and ``add_inline_comment``). The UNO sidecar is
mocked via ``monkeypatch`` so the suite has no external dependencies.
"""

from __future__ import annotations

import uuid
from io import BytesIO
from typing import Any

import pytest
from docx import Document as DocxDocument
from sqlmodel import Session

import backend.core.wopi.uno_client as uno_client
from backend.core.agent.document_workspace.tool import DocumentWorkspaceControlTool
from backend.core.auth.base import AuthUser
from backend.core.wopi.locks import _key as _lock_key
from backend.models.access.users import User
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.provenance.mutation_gateway import create_provenance_operation

pytestmark = pytest.mark.usefixtures("async_redis", "redis_client")


_BLOB_ETAG = "fixture-etag-v1"
_DOCX_BEFORE = b"PK\x03\x04before-the-edit"
_DOCX_AFTER = b"PK\x03\x04after-the-edit"


def _seed_blocknote_workspace(db_session: Session, project: Project) -> DocumentWorkspace:
    """Legacy BlockNote workspace — no ``blob_key``."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Legacy memo",
        materialized_text="original text",
        legacy_blocknote_json={},
        settings_json={},
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _seed_docx_workspace(db_session: Session, project: Project) -> DocumentWorkspace:
    """LibreOffice-port workspace — ``blob_key`` populated, real blob
    seeded in object storage."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Docx memo",
        materialized_text="",
        legacy_blocknote_json={},
        settings_json={},
    )
    workspace.blob_key = f"document-workspaces/{workspace.id}/v{_BLOB_ETAG}.docx"
    workspace.blob_etag = _BLOB_ETAG
    workspace.format = "docx"
    workspace.size_bytes = len(_DOCX_BEFORE)
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    get_object_storage().put(
        workspace.blob_key,  # type: ignore[arg-type]
        _DOCX_BEFORE,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    return workspace


def _seed_valid_docx_workspace(
    db_session: Session,
    project: Project,
    *,
    title: str = "Docx template",
) -> DocumentWorkspace:
    doc = DocxDocument()
    doc.add_paragraph("Audit Title: xxxxx")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Responsible person"
    table.cell(0, 1).text = "Who is responsible"
    source = BytesIO()
    doc.save(source)
    data = source.getvalue()
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name=title,
        materialized_text="Audit Title: xxxxx",
        legacy_blocknote_json={},
        settings_json={},
    )
    workspace.blob_key = f"document-workspaces/{workspace.id}/valid-template.docx"
    workspace.blob_etag = "valid-template"
    workspace.format = "docx"
    workspace.size_bytes = len(data)
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    get_object_storage().put(
        workspace.blob_key,  # type: ignore[arg-type]
        data,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    return workspace


@pytest.fixture
def tool(session_factory, project: Project, admin_user: User) -> DocumentWorkspaceControlTool:
    auth_user = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=admin_user.is_admin,
    )
    return DocumentWorkspaceControlTool(session_factory, project.id, admin_user.id, auth_user)


# ---------------------------------------------------------------------------
# _edit_text branching: workspaces without a blob_key are refused
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_replace_text_on_workspace_without_blob_returns_clean_error(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    """Post-cutover, every workspace must have a ``blob_key``. The
    BlockNote ``materialized_text`` fallback was deleted in iter 12;
    a workspace without a blob is unmigrated and the agent surfaces a
    clean error instead of silently mutating the legacy cache."""
    workspace = _seed_blocknote_workspace(db_session, project)
    uno_called = {"any": False}

    def _fail(*args: Any, **kwargs: Any) -> Any:
        uno_called["any"] = True
        raise AssertionError("UNO client should not be reached on a no-blob workspace")

    monkeypatch.setattr(uno_client, "append_paragraph", _fail)
    monkeypatch.setattr(uno_client, "find_replace", _fail)

    result = await tool.execute(
        {
            "action": "replace_text",
            "workspace_id": str(workspace.id),
            "text": "rewritten",
        }
    )
    assert "error" in result, result
    assert "no docx blob" in result["error"].lower()
    assert uno_called["any"] is False
    db_session.expire_all()
    # The fallback would have mutated materialized_text — verify it
    # stayed at the original value.
    assert db_session.get(DocumentWorkspace, workspace.id).materialized_text == "original text"


# ---------------------------------------------------------------------------
# _edit_text branching: docx workspaces use markdown replace and UNO append
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_replace_text_on_docx_workspace_renders_markdown_docx(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    captured: dict[str, Any] = {}

    def _fake_pandoc(text: str) -> bytes:
        captured["text"] = text
        return _DOCX_AFTER

    def _fail_uno(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("whole-document replace should not route through UNO")

    monkeypatch.setattr(
        "backend.core.agent.document_workspace.write_actions.pandoc_md_to_docx",
        _fake_pandoc,
    )
    monkeypatch.setattr(uno_client, "append_paragraph", _fail_uno)
    monkeypatch.setattr(uno_client, "find_replace", _fail_uno)

    text = "# Weekly Audit Report\n\n## Finding\n\n- Evidence-backed issue"
    result = await tool.execute(
        {
            "action": "replace_text",
            "workspace_id": str(workspace.id),
            "text": text,
        }
    )

    assert "error" not in result, result
    assert captured["text"] == text
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.blob_etag != _BLOB_ETAG
    assert refreshed.size_bytes == len(_DOCX_AFTER)
    assert refreshed.materialized_text == text
    assert get_object_storage().get(refreshed.blob_key) == _DOCX_AFTER  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_append_text_on_docx_workspace_routes_through_uno(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    captured: dict[str, Any] = {}

    def _fake_append(input_bytes: bytes, *, text: str, style: str | None = None) -> bytes:
        captured["input_bytes"] = input_bytes
        captured["text"] = text
        return _DOCX_AFTER

    monkeypatch.setattr(uno_client, "append_paragraph", _fake_append)

    result = await tool.execute(
        {
            "action": "append_text",
            "workspace_id": str(workspace.id),
            "text": "appended by agent",
        }
    )
    assert "error" not in result, result
    assert captured["input_bytes"] == _DOCX_BEFORE
    assert captured["text"] == "appended by agent"
    # Workspace columns advanced.
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed.blob_etag != _BLOB_ETAG  # bumped
    assert refreshed.size_bytes == len(_DOCX_AFTER)
    # The new blob is in object storage.
    assert get_object_storage().get(refreshed.blob_key) == _DOCX_AFTER


@pytest.mark.asyncio
async def test_append_text_recovers_missing_docx_blob_before_uno(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    create_provenance_operation(
        db_session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type="test_cached_body",
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter=EmitterEnvelope(tool_name="test_docx_recovery"),
    )
    workspace.materialized_text = "Recoverable cached body"
    db_session.add(workspace)
    db_session.commit()
    get_object_storage().delete(workspace.blob_key)  # type: ignore[arg-type]
    recovered_docx = b"PK\x03\x04recovered-from-cache"
    captured: dict[str, Any] = {}

    def _fake_append(input_bytes: bytes, *, text: str, style: str | None = None) -> bytes:
        captured["input_bytes"] = input_bytes
        captured["text"] = text
        return _DOCX_AFTER

    monkeypatch.setattr("backend.core.wopi.seed.pandoc_md_to_docx", lambda _text: recovered_docx)
    monkeypatch.setattr(uno_client, "append_paragraph", _fake_append)

    result = await tool.execute(
        {
            "action": "append_text",
            "workspace_id": str(workspace.id),
            "text": "appended after repair",
        }
    )

    assert "error" not in result, result
    assert captured["input_bytes"] == recovered_docx
    assert captured["text"] == "appended after repair"
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed is not None
    assert refreshed.blob_key != f"document-workspaces/{workspace.id}/v{_BLOB_ETAG}.docx"
    assert get_object_storage().get(refreshed.blob_key) == _DOCX_AFTER


# ---------------------------------------------------------------------------
# Native artifact loop: inspect -> replace -> render-check
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_native_inspect_reads_docx_structure(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _seed_valid_docx_workspace(db_session, project)

    result = await tool.execute(
        {
            "action": "native_inspect",
            "workspace_id": str(workspace.id),
        }
    )

    assert "error" not in result, result
    assert result["render_hint"] == "document_workspace_native_inspect"
    assert result["table_count"] == 1
    assert "Audit Title: xxxxx" in result["placeholder_candidates"]
    assert result["download_formats"] == ["docx", "pdf"]


@pytest.mark.asyncio
async def test_native_replace_updates_real_docx_blob(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _seed_valid_docx_workspace(db_session, project)

    result = await tool.execute(
        {
            "action": "native_replace",
            "workspace_id": str(workspace.id),
            "replacements": [
                {
                    "find_text": "Audit Title: xxxxx",
                    "replace_with": "Audit Title: Quarterly Controls Audit",
                },
                {
                    "find_text": "Who is responsible",
                    "replace_with": "Dana Patel",
                },
            ],
        }
    )

    assert "error" not in result, result
    assert result["replacements_count"] == 2
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed is not None
    assert refreshed.blob_etag != "valid-template"
    edited = DocxDocument(BytesIO(get_object_storage().get(refreshed.blob_key)))  # type: ignore[arg-type]
    assert edited.paragraphs[0].text == "Audit Title: Quarterly Controls Audit"
    assert edited.tables[0].cell(0, 1).text == "Dana Patel"


@pytest.mark.asyncio
async def test_native_replace_refuses_zero_change(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _seed_valid_docx_workspace(db_session, project)

    result = await tool.execute(
        {
            "action": "native_replace",
            "workspace_id": str(workspace.id),
            "replacements": [
                {
                    "find_text": "Missing placeholder",
                    "replace_with": "Dana Patel",
                }
            ],
        }
    )

    assert "error" in result, result
    assert result["replacements_count"] == 0
    db_session.expire_all()
    assert db_session.get(DocumentWorkspace, workspace.id).blob_etag == "valid-template"


@pytest.mark.asyncio
async def test_render_check_converts_current_docx(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_valid_docx_workspace(db_session, project)
    captured: dict[str, Any] = {}

    def _fake_convert(input_bytes: bytes, *, to_format: str) -> bytes:
        captured["input_bytes"] = input_bytes
        captured["to_format"] = to_format
        return b"%PDF-1.4 fake"

    monkeypatch.setattr(uno_client, "convert", _fake_convert)

    result = await tool.execute(
        {
            "action": "render_check",
            "workspace_id": str(workspace.id),
        }
    )

    assert "error" not in result, result
    assert result["status"] == "rendered"
    assert result["format"] == "pdf"
    assert result["download_formats"] == ["docx", "pdf"]
    assert captured["to_format"] == "pdf"


# ---------------------------------------------------------------------------
# Lock guard: refuses writes when a different process holds the WOPI lock
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_refuses_write_when_user_holds_wopi_lock(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
    redis_client,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    # Seed a real-looking WOPI lock — same keyspace the WOPI host writes.
    redis_client.set(_lock_key(str(workspace.id)), "collabora-user-lock", ex=900)

    def _fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("UNO client must not be called while a user is editing")

    monkeypatch.setattr(uno_client, "append_paragraph", _fail)
    monkeypatch.setattr(uno_client, "find_replace", _fail)

    result = await tool.execute(
        {
            "action": "append_text",
            "workspace_id": str(workspace.id),
            "text": "should be blocked",
        }
    )
    assert "error" in result
    assert "being edited" in result["error"].lower()


# ---------------------------------------------------------------------------
# replace_text_at
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_replace_text_at_invokes_find_replace_and_persists(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    captured: dict[str, Any] = {}

    def _fake_fr(input_bytes: bytes, replacements) -> tuple[bytes, int]:
        captured["replacements"] = [r.to_dict() for r in replacements]
        return _DOCX_AFTER, 1

    monkeypatch.setattr(uno_client, "find_replace", _fake_fr)

    result = await tool.execute(
        {
            "action": "replace_text_at",
            "workspace_id": str(workspace.id),
            "find_text": "old phrase",
            "replace_with": "new phrase",
        }
    )
    assert "error" not in result, result
    assert result["replacements_count"] == 1
    assert captured["replacements"] == [
        {
            "find": "old phrase",
            "replace": "new phrase",
            "regex": False,
            "match_case": False,
            "whole_word": False,
        }
    ]


@pytest.mark.asyncio
async def test_replace_text_at_returns_clean_error_when_zero_matches(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    monkeypatch.setattr(uno_client, "find_replace", lambda *_, **__: (_DOCX_BEFORE, 0))

    result = await tool.execute(
        {
            "action": "replace_text_at",
            "workspace_id": str(workspace.id),
            "find_text": "not in document",
            "replace_with": "x",
        }
    )
    assert "error" in result
    assert "not found" in result["error"].lower()
    assert result["replacements_count"] == 0


@pytest.mark.asyncio
async def test_replace_text_at_rejects_blocknote_workspace(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _seed_blocknote_workspace(db_session, project)
    result = await tool.execute(
        {
            "action": "replace_text_at",
            "workspace_id": str(workspace.id),
            "find_text": "x",
            "replace_with": "y",
        }
    )
    assert "error" in result
    assert "docx-backed" in result["error"].lower()


# ---------------------------------------------------------------------------
# add_inline_comment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_inline_comment_routes_through_uno_with_author(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    captured: dict[str, Any] = {}

    def _fake_insert(
        input_bytes: bytes,
        *,
        anchor_find: str,
        body: str,
        author: str,
        initials: str = "",
    ) -> bytes:
        captured["anchor"] = anchor_find
        captured["body"] = body
        captured["author"] = author
        return _DOCX_AFTER

    monkeypatch.setattr(uno_client, "insert_comment", _fake_insert)

    result = await tool.execute(
        {
            "action": "add_inline_comment",
            "workspace_id": str(workspace.id),
            "anchor_text": "important",
            "body": "review this paragraph",
        }
    )
    assert "error" not in result, result
    assert captured["anchor"] == "important"
    assert captured["body"] == "review this paragraph"
    # Author falls back to display_name / email.
    assert captured["author"] in (admin_user.display_name, admin_user.email, "Lodge Agent")


@pytest.mark.asyncio
async def test_add_inline_comment_surfaces_404_when_anchor_not_found(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)

    def _fail_with_404(*_args: Any, **_kwargs: Any) -> bytes:
        raise uno_client.UnoSidecarError(status=404, detail="anchor text not found: 'nope'")

    monkeypatch.setattr(uno_client, "insert_comment", _fail_with_404)

    result = await tool.execute(
        {
            "action": "add_inline_comment",
            "workspace_id": str(workspace.id),
            "anchor_text": "nope",
            "body": "x",
        }
    )
    assert "error" in result
    assert "anchor_text not found" in result["error"]


@pytest.mark.asyncio
async def test_add_inline_comment_rejects_blocknote_workspace(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _seed_blocknote_workspace(db_session, project)
    result = await tool.execute(
        {
            "action": "add_inline_comment",
            "workspace_id": str(workspace.id),
            "anchor_text": "x",
            "body": "y",
        }
    )
    assert "error" in result
    assert "docx-backed" in result["error"].lower()


# ---------------------------------------------------------------------------
# Sidecar failure modes propagate as clean agent errors
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_append_text_surfaces_uno_unavailable_as_agent_error(
    tool: DocumentWorkspaceControlTool,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _seed_docx_workspace(db_session, project)

    def _unavailable(*_args: Any, **_kwargs: Any) -> bytes:
        raise uno_client.UnoSidecarUnavailable("UNO sidecar at http://uno:9100 did not respond")

    monkeypatch.setattr(
        tool,
        "_load_current_blob",
        lambda _session, _workspace: _DOCX_BEFORE,
    )
    monkeypatch.setattr(uno_client, "append_paragraph", _unavailable)

    result = await tool.execute(
        {
            "action": "append_text",
            "workspace_id": str(workspace.id),
            "text": "x",
        }
    )
    assert "error" in result
    assert "docx" in result["error"].lower() or "uno sidecar" in result["error"].lower()
