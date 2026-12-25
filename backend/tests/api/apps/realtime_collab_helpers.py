"""Shared helpers for realtime collaboration API tests."""

# ruff: noqa: F401

from __future__ import annotations

import uuid
from datetime import date, timedelta
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.audit.logs import AuditLog
from backend.models.communications.conversations import Conversation
from backend.models.communications.realtime_connections import RealtimeConnection
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.usefixtures("async_redis")


def _irb_metadata(approval_date: date, expiration_date: date) -> dict[str, str]:
    return {
        "review_type": "Expedited",
        "approval_date": approval_date.isoformat(),
        "expiration_date": expiration_date.isoformat(),
    }


def _document(session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        title="Interview transcript",
        source_path="interviews/a.txt",
        mime_type="text/plain",
        tenant_id=project.tenant_id,
        project_id=project.id,
        processing_status="complete",
        chunk_count=2,
    )
    session.add(doc)
    session.flush()
    session.add(
        DocumentChunk(
            tenant_id=project.tenant_id,
            document_id=doc.id,
            chunk_index=0,
            content="First paragraph.",
            token_count=2,
        )
    )
    session.add(
        DocumentChunk(
            tenant_id=project.tenant_id,
            document_id=doc.id,
            chunk_index=1,
            content="Second paragraph.",
            token_count=2,
        )
    )
    session.commit()
    session.refresh(doc)
    return doc


def _seed_conversation(db_session: Session, project, user, **kwargs) -> Conversation:
    conv = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        title=kwargs.get("title", "test"),
        cross_filter_state=kwargs.get("cross_filter_state"),
    )
    db_session.add(conv)
    db_session.commit()
    db_session.refresh(conv)
    return conv


__all__ = [name for name in globals() if not name.startswith("__")]
