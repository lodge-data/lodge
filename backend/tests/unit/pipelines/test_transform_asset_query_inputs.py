from __future__ import annotations

import textwrap
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.tables.duckdb import read_datatable_rows
from backend.core.transforms.execution.python import execute_python_transform
from backend.core.transforms.execution.sql import TransformExecutionError, execute_sql_transform
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.transforms.input_contract import validate_transform_inputs

pytestmark = pytest.mark.unit


_FAST_KW = {
    "timeout_seconds": 30,
    "memory_mb": 512,
    "cpu_seconds": 20,
    "file_mb": 64,
    "proc_cap": 32,
}


def _seed_connector(session: Session, project: Project, *, display_name: str = "Gmail"):
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="gmail",
        display_name=display_name,
        credentials_encrypted="test",
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


def _seed_document(
    session: Session,
    project: Project,
    connector: ConnectorConfig,
    *,
    title: str,
    body: str,
    metadata: dict | None = None,
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"gmail://{title}",
        mime_type="message/rfc822",
        kind="text",
        connector_config_id=connector.id,
        processing_status="complete",
        chunk_count=1,
        extra_metadata=metadata or {},
    )
    session.add(doc)
    session.flush()
    session.add(
        DocumentChunk(
            id=uuid.uuid4(),
            document_id=doc.id,
            chunk_index=0,
            content=body,
            token_count=len(body.split()),
            metadata_json={},
        )
    )
    session.commit()
    session.refresh(doc)
    return doc


def _seed_transform(
    session: Session,
    project: Project,
    *,
    kind: str,
    source_code: str,
    inputs: list[dict],
    display_name: str,
) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=display_name,
        kind=kind,
        source_code=source_code,
        inputs=inputs,
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def _document_query_input(connector: ConnectorConfig, *, name: str = "docs") -> dict:
    return {
        "kind": "document",
        "mode": "query",
        "name": name,
        "where": {
            "connector_id": str(connector.id),
            "processing_status": "complete",
        },
    }


def test_input_contract_accepts_document_query_connector_scope(
    db_session: Session,
    project: Project,
) -> None:
    connector = _seed_connector(db_session, project)

    validate_transform_inputs(
        db_session,
        project_id=project.id,
        inputs=[_document_query_input(connector)],
    )


def test_python_transform_receives_connector_documents_dataframe(
    db_session: Session,
    project: Project,
) -> None:
    connector = _seed_connector(db_session, project)
    doc = _seed_document(
        db_session,
        project,
        connector,
        title="Grant update",
        body="Subject: Grant update\nKeyword: lodge\nThe report is ready.",
        metadata={"mailbox": "alerts"},
    )
    _seed_document(
        db_session,
        project,
        connector,
        title="Other update",
        body="Subject: Other update\nKeyword: lodge",
    )
    source = textwrap.dedent(
        """
        def transform(inputs):
            docs = inputs["docs"]
            out = docs[docs["title"] == "Grant update"][["document_id", "title", "content"]]
            return out.reset_index(drop=True)
        """
    )
    transform = _seed_transform(
        db_session,
        project,
        kind="python",
        source_code=source,
        inputs=[
            {
                "kind": "document",
                "mode": "query",
                "name": "docs",
                "where": {"processing_status": "complete"},
            }
        ],
        display_name="Parsed Email Alerts",
    )

    result = execute_python_transform(db_session, transform, **_FAST_KW)
    db_session.commit()

    rows = db_session.execute(
        text(f'SELECT document_id, title, content FROM "{result.pg_table_name}"')
    ).all()
    assert rows == [
        (
            str(doc.id),
            "Grant update",
            "Subject: Grant update\nKeyword: lodge\nThe report is ready.",
        )
    ]

    edges = db_session.exec(
        select(AssetEdge).where(col(AssetEdge.downstream_id) == result.output_datatable_id)
    ).all()
    derived = [edge for edge in edges if edge.edge_type == "derived_from"]
    assert {edge.upstream_kind for edge in derived} >= {"connector", "document"}
    assert doc.id in {edge.upstream_id for edge in derived}
    assert connector.id in {edge.upstream_id for edge in derived}


def test_sql_transform_can_select_from_document_query_alias(
    db_session: Session,
    project: Project,
) -> None:
    connector = _seed_connector(db_session, project)
    _seed_document(
        db_session,
        project,
        connector,
        title="SQL mail",
        body="Subject: SQL mail\nKeyword: sql",
    )
    transform = _seed_transform(
        db_session,
        project,
        kind="sql",
        source_code="SELECT title, content FROM docs WHERE title = 'SQL mail'",
        inputs=[_document_query_input(connector)],
        display_name="SQL Document Query",
    )

    result = execute_sql_transform(db_session, transform)
    db_session.commit()

    output = db_session.get(DataTable, result.output_datatable_id)
    assert output is not None
    rows = read_datatable_rows(db_session, output).rows
    assert rows == [{"title": "SQL mail", "content": "Subject: SQL mail\nKeyword: sql"}]


def test_sql_transform_gets_stable_document_columns_for_empty_query(
    db_session: Session,
    project: Project,
) -> None:
    connector = _seed_connector(db_session, project)
    transform = _seed_transform(
        db_session,
        project,
        kind="sql",
        source_code="SELECT count(*) AS doc_count FROM docs WHERE content IS NOT NULL",
        inputs=[_document_query_input(connector)],
        display_name="SQL Empty Document Query",
    )

    result = execute_sql_transform(db_session, transform)
    db_session.commit()

    output = db_session.get(DataTable, result.output_datatable_id)
    assert output is not None
    rows = read_datatable_rows(db_session, output).rows
    assert rows == [{"doc_count": 0}]


def test_sql_transform_rejects_schema_qualified_document_query_alias(
    db_session: Session,
    project: Project,
) -> None:
    connector = _seed_connector(db_session, project)
    _seed_document(
        db_session,
        project,
        connector,
        title="SQL mail",
        body="Subject: SQL mail\nKeyword: sql",
    )
    transform = _seed_transform(
        db_session,
        project,
        kind="sql",
        source_code="SELECT title FROM pg_catalog.docs",
        inputs=[_document_query_input(connector)],
        display_name="SQL Document Query Alias Guard",
    )

    with pytest.raises(TransformExecutionError, match="without a schema"):
        execute_sql_transform(db_session, transform)
