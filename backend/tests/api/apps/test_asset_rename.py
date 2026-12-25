"""Tests for the polymorphic asset rename endpoint."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_document(session: Session, project: Project, *, title: str = "Original") -> Document:
    doc = Document(
        project_id=project.id,
        title=title,
        source_path="/seed/original.txt",
        chunk_count=0,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def test_renames_document_and_records_activity_and_audit(
    admin_client: TestClient,
    project: Project,
    db_session: Session,
) -> None:
    doc = _seed_document(db_session, project)

    res = admin_client.patch(
        f"/api/assets/document/{doc.id}/name",
        json={"name": "Renamed document"},
    )

    assert res.status_code == 200, res.text
    assert res.json() == {
        "kind": "document",
        "id": str(doc.id),
        "name": "Renamed document",
        "old_name": "Original",
        "renamed": True,
    }
    db_session.expire(doc)
    db_session.refresh(doc)
    assert doc.title == "Renamed document"

    event = db_session.scalars(
        sa.select(DomainEvent)
        .where(DomainEvent.asset_id == doc.id)
        .where(DomainEvent.verb == "asset.renamed")
    ).one()
    assert event.asset_kind == "document"
    assert event.project_id == project.id
    assert event.payload == {
        "old_name": "Original",
        "new_name": "Renamed document",
    }

    audit = db_session.scalars(
        sa.select(AuditLog)
        .where(AuditLog.event_type == "asset.rename")
        .where(AuditLog.target_type == "document")
        .where(AuditLog.target_id == str(doc.id))
    ).one()
    assert audit.details["project_id"] == str(project.id)
    assert audit.details["old_name"] == "Original"
    assert audit.details["new_name"] == "Renamed document"


def test_uses_registered_name_column_for_datatables(
    admin_client: TestClient,
    project: Project,
    db_session: Session,
) -> None:
    table = DataTable(
        project_id=project.id,
        display_name="Original table",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=[],
        row_count=0,
        source_filename="original.csv",
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)

    res = admin_client.patch(
        f"/api/assets/datatable/{table.id}/name",
        json={"name": "Renamed table"},
    )

    assert res.status_code == 200, res.text
    db_session.expire(table)
    db_session.refresh(table)
    assert table.display_name == "Renamed table"


def test_noop_rename_does_not_emit_activity(
    admin_client: TestClient,
    project: Project,
    db_session: Session,
) -> None:
    doc = _seed_document(db_session, project, title="Same")

    res = admin_client.patch(
        f"/api/assets/document/{doc.id}/name",
        json={"name": "Same"},
    )

    assert res.status_code == 200, res.text
    assert res.json()["renamed"] is False
    events = db_session.scalars(
        sa.select(DomainEvent)
        .where(DomainEvent.asset_id == doc.id)
        .where(DomainEvent.verb == "asset.renamed")
    ).all()
    assert events == []


def test_non_member_is_404(
    user_client: TestClient,
    project: Project,
    db_session: Session,
) -> None:
    doc = _seed_document(db_session, project)

    res = user_client.patch(
        f"/api/assets/document/{doc.id}/name",
        json={"name": "Blocked"},
    )

    assert res.status_code == 404
