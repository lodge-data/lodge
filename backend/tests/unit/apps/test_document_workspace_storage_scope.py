"""Document background reads bind the persisted asset's storage namespace."""

from __future__ import annotations

import hashlib
import uuid

import pytest

import backend.core.workspace_materialization.document_workspace as materializer
import backend.workers.documents.workspace_reextract as reextract
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import (
    TenantScopedBackend,
    current_storage_scope_prefix,
    project_storage_scope,
)


@pytest.mark.parametrize("tenant_id", [None, uuid.UUID("00000000-0000-4000-8000-000000000123")])
def test_worker_reads_the_workspaces_scope_and_restores_the_callers_scope(
    tenant_id, tmp_path, monkeypatch
):
    workspace = DocumentWorkspace(
        tenant_id=tenant_id,
        project_id=uuid.uuid4(),
        name="Scoped document",
        blob_key="document-workspaces/scope-test/current.docx",
        materialized_text="Current document text",
        materialized_text_hash=hashlib.sha256(b"Current document text").hexdigest(),
    )
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    with project_storage_scope(workspace.tenant_id, workspace.project_id):
        storage.put(workspace.blob_key, b"docx-content")
    monkeypatch.setattr(reextract, "visible_scoped_row_or_none", lambda *_: workspace)
    monkeypatch.setattr(reextract, "get_object_storage", lambda: storage)
    observed = []

    def extract(data):
        observed.append(data)
        return {"text": "Current document text"}

    monkeypatch.setattr(reextract.uno_client, "extract_text", extract)
    with project_storage_scope(None, uuid.uuid4()):
        caller_scope = current_storage_scope_prefix()
        reextract._reextract_with_session(object(), workspace.id)
        assert current_storage_scope_prefix() == caller_scope
        assert not storage.exists(workspace.blob_key)
    assert observed == [b"docx-content"]


@pytest.mark.parametrize("tenant_id", [None, uuid.UUID("00000000-0000-4000-8000-000000000123")])
def test_materialization_reads_the_selected_snapshot_in_the_workspaces_scope(
    tenant_id, tmp_path, monkeypatch
):
    workspace = DocumentWorkspace(
        tenant_id=tenant_id,
        project_id=uuid.uuid4(),
        name="Versioned document",
        blob_key="document-workspaces/scope-test/current.docx",
        format="docx",
    )
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    snapshot = {"blob_key": "document-workspaces/scope-test/historical.docx", "format": "docx"}
    with project_storage_scope(workspace.tenant_id, workspace.project_id):
        storage.put(workspace.blob_key, b"current")
        storage.put(snapshot["blob_key"], b"historical")
    monkeypatch.setattr(materializer, "get_object_storage", lambda: storage)
    with project_storage_scope(None, uuid.uuid4()):
        caller_scope = current_storage_scope_prefix()
        payload = materializer._workspace_original_blob(workspace, snapshot)
        assert payload["bytes"] == b"historical"
        assert current_storage_scope_prefix() == caller_scope
        assert not storage.exists(snapshot["blob_key"])
