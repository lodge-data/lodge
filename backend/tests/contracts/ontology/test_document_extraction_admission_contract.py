"""Extraction is opt-in at the public job boundary and before any source cleanup."""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import Mock

from backend.models.documents.documents import Document


def test_unconfigured_document_cannot_enqueue_extraction(
    admin_client, db_session, project, monkeypatch
):
    document = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="Contract boundary source",
        source_path="/fixture/contract-boundary.txt",
        processing_status="complete",
        kind="text",
        chunk_count=1,
    )
    db_session.add(document)
    db_session.commit()
    enqueue = Mock()
    monkeypatch.setattr(
        "backend.api.admin_ontology.extraction_batches.routes.enqueue_extraction_batch", enqueue
    )
    response = admin_client.post(
        "/api/admin/ontology/extraction-batches",
        json={"project_id": str(project.id), "scope_kind": "all"},
    )
    assert response.status_code == 400, response.text
    enqueue.assert_not_called()


def test_materializer_uses_admission_before_cleaning_existing_outputs():
    root = Path(__file__).resolve().parents[4]
    module = ast.parse((root / "backend/modules/asset_graph/assets/entities.py").read_text())
    compute = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "materialize_entities"
    )
    calls = {
        node.func.id: node.lineno
        for node in ast.walk(compute)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert (
        calls["require_document_extraction_contract"]
        < calls["cleanup_document_entity_contributions"]
    )
    assert (
        calls["require_document_extraction_contract"]
        < calls["start_document_entity_projection_run"]
    )
