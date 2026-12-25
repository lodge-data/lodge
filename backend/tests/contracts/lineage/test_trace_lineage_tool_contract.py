"""Agent trace_lineage tool evidence contract."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlmodel import Session

from backend.core.agent.lineage_trace_tool import TraceLineageTool
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge

pytestmark = pytest.mark.unit


def _seed_document(session: Session, project: Project, title: str) -> Document:
    if project.tenant_id is None:
        project.tenant_id = uuid.uuid4()
        session.add(project)
        session.flush()
    doc = Document(
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=0,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


@pytest.mark.asyncio
async def test_trace_lineage_tool_returns_cited_edge_evidence(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    source = _seed_document(db_session, project, "tool-source.txt")
    answer = _seed_document(db_session, project, "tool-answer.txt")
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=source.id,
        downstream_kind=AssetKind.DOCUMENT,
        downstream_id=answer.id,
        edge_type="quotes_from",
        tenant_id=project.tenant_id,
        locator={"paragraph_id": 2},
        edge_metadata={"target_locator": {"paragraph_id": 7}},
    )
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    tool = TraceLineageTool(session_factory, project.id, uuid.UUID(str(admin_user.id)))

    result = await tool.execute(
        {
            "kind": "document",
            "asset_id": str(answer.id),
            "direction": "upstream",
            "depth": 2,
            "locator": {"paragraph_id": 7},
        }
    )

    assert result["summary"]["completeness"] == "complete_path"
    assert result["summary"]["edge_count"] == 1
    assert result["evidence"][0]["source_locator"] == {"paragraph_id": 2}
    assert result["evidence"][0]["target_locator"] == {"paragraph_id": 7}
    assert "quotes_from" in result["evidence"][0]["relationship"]
