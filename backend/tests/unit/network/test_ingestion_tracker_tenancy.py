"""Documents carry their project's tenant from birth.

Regression coverage for the legacy NULL-tenant document bug: every creation
path funnels through ``record_processed`` (uploads, connectors, automation
code-node document outputs via ``pipeline.process_file``), and it never
stamped ``tenant_id``. Tenant-scoped config reads (ontology contract compile,
resolution-contract lookup) then missed every tenanted row, silently
degrading extraction to entities-only. Migration 0341 backfills historical
rows; these tests pin the write path.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.ingestion.tracker import record_processed
from backend.models.projects.projects import Project


def test_record_processed_stamps_project_tenant_on_create(
    db_session: Session, project: Project
) -> None:
    doc = record_processed(
        db_session,
        source_path="tracker-tenancy/create.txt",
        title="create",
        mime_type="text/plain",
        project_id=project.id,
        content_hash="hash-1",
        chunk_count=1,
    )

    assert project.tenant_id is not None  # fixture guard
    assert doc.tenant_id == project.tenant_id


def test_record_processed_backfills_null_tenant_on_update(
    db_session: Session, project: Project
) -> None:
    doc = record_processed(
        db_session,
        source_path="tracker-tenancy/update.txt",
        title="update",
        mime_type="text/plain",
        project_id=project.id,
        content_hash="hash-1",
        chunk_count=1,
    )
    # Regress the row to the legacy pre-tenancy shape.
    doc.tenant_id = None
    db_session.add(doc)
    db_session.commit()

    updated = record_processed(
        db_session,
        source_path="tracker-tenancy/update.txt",
        title="update",
        mime_type="text/plain",
        project_id=project.id,
        content_hash="hash-2",
        chunk_count=2,
    )

    assert updated.id == doc.id
    assert updated.tenant_id == project.tenant_id


def test_record_processed_brings_back_a_deleted_document(
    db_session: Session, project: Project
) -> None:
    from datetime import datetime, timezone

    doc = record_processed(
        db_session,
        source_path="tracker-tenancy/deleted.pdf",
        title="deleted",
        mime_type="application/pdf",
        project_id=project.id,
        content_hash="hash-1",
        chunk_count=1,
    )
    doc.deleted_at = datetime.now(timezone.utc)
    doc.archived_at = datetime.now(timezone.utc)
    db_session.add(doc)
    db_session.commit()

    restored = record_processed(
        db_session,
        source_path="tracker-tenancy/deleted.pdf",
        title="deleted",
        mime_type="application/pdf",
        project_id=project.id,
        content_hash="hash-1",
        chunk_count=1,
    )

    assert restored.id == doc.id
    assert restored.deleted_at is None
    assert restored.archived_at is None
