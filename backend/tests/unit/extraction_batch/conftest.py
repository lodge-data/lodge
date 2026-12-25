"""Committed-data world for extraction-batch runner tests.

The runner drives a ThreadPoolExecutor, so worker threads open their own
sessions concurrently with the main loop. The rolled-back ``db_session`` fixture
cannot back that (shared session across threads is unsafe, and separate
connections cannot see its uncommitted rows), so these tests seed COMMITTED rows
on the shared engine and hand the runner a fresh-session-per-call factory. The
``world`` fixture tracks what it created and deletes it on teardown.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.core.auth.local import hash_password
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_DOCUMENT_SUCCEEDED,
    BATCH_STATUS_QUEUED,
    OntologyExtractionBatch,
    OntologyExtractionBatchDocument,
)
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.asset_graph.core.dynamic_partitions import DynamicPartitionKey
from backend.modules.asset_graph.dispatch.status import execution_dedupe_key
from backend.tests.support.acting_person import acting_as
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction


class CommittedWorld:
    """A committed project + helpers to seed documents / executions / batches."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.tenant_id = uuid.uuid4()
        self._doc_ids: list[uuid.UUID] = []
        with self.session() as session:
            session.add(
                Tenant(id=self.tenant_id, name=f"Batch {self.tenant_id}", slug=self.tenant_id.hex)
            )
            session.commit()
            user = User(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                email=f"batch-{uuid.uuid4().hex[:10]}@test.local",
                display_name="batch-runner",
                hashed_password=hash_password("test-password-1234"),
                is_admin=True,
                is_active=True,
            )
            session.add(user)
            session.commit()
            self.user_id = user.id
            project = Project(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                name="batch-runner-project",
                description="",
                owner_id=user.id,
            )
            session.add(project)
            session.commit()
            self.project_id = project.id

    def session(self) -> Session:
        return Session(self.engine)

    @property
    def factory(self) -> Callable[[], Session]:
        engine = self.engine

        def _factory() -> Session:
            return Session(engine)

        return _factory

    def add_document(
        self,
        *,
        updated_at: datetime | None = None,
        chunk_count: int = 1,
        processing_status: str = "complete",
        kind: str = "text",
    ) -> uuid.UUID:
        with self.session() as session:
            document = Document(
                id=uuid.uuid4(),
                tenant_id=self.tenant_id,
                project_id=self.project_id,
                title="batch-doc",
                source_path=f"/docs/{uuid.uuid4().hex}.txt",
                mime_type="text/plain",
                kind=kind,
                processing_status=processing_status,
                chunk_count=chunk_count,
            )
            if updated_at is not None:
                document.updated_at = updated_at
            session.add(document)
            configure_document_extraction(session, document)
            session.commit()
            self._doc_ids.append(document.id)
            return document.id

    def add_succeeded_execution(
        self, document_id: uuid.UUID, *, last_finished_at: datetime
    ) -> None:
        with self.session() as session:
            session.add(
                AssetGraphExecution(
                    tenant_id=self.tenant_id,
                    asset_key="entities",
                    partition_key=str(document_id),
                    dedupe_key=execution_dedupe_key("entities", str(document_id), self.tenant_id),
                    status=AssetGraphExecutionStatus.SUCCEEDED,
                    attempts=1,
                    source="test",
                    last_finished_at=last_finished_at,
                )
            )
            session.commit()

    def create_batch(
        self,
        *,
        scope_kind: str,
        document_ids: list[uuid.UUID] | None = None,
        config: dict | None = None,
        status: str = BATCH_STATUS_QUEUED,
        processed: list[uuid.UUID] | None = None,
        processed_status: str = BATCH_DOCUMENT_SUCCEEDED,
        succeeded: int = 0,
        failed: int = 0,
        skipped: int = 0,
        total_documents: int = 0,
        started_at: datetime | None = None,
        heartbeat_at: datetime | None = None,
        runner_token: uuid.UUID | None = None,
    ) -> uuid.UUID:
        with self.session() as session:
            batch = OntologyExtractionBatch(
                project_id=self.project_id,
                tenant_id=self.tenant_id,
                actor_id=self.user_id,
                scope_kind=scope_kind,
                document_ids=[str(d) for d in (document_ids or [])],
                config=config or {},
                status=status,
                succeeded=succeeded,
                failed=failed,
                skipped=skipped,
                total_documents=total_documents,
                started_at=started_at,
                heartbeat_at=heartbeat_at,
                runner_token=runner_token,
            )
            session.add(batch)
            session.commit()
            # Seed the resume ledger: pre-existing child rows mark documents a
            # prior run already finished (default: succeeded).
            for document_id in processed or []:
                session.add(
                    OntologyExtractionBatchDocument(
                        batch_id=batch.id,
                        tenant_id=self.tenant_id,
                        document_id=document_id,
                        status=processed_status,
                    )
                )
            session.commit()
            return batch.id

    def get_batch(self, batch_id: uuid.UUID) -> OntologyExtractionBatch:
        with self.session() as session:
            batch = session.get(OntologyExtractionBatch, batch_id)
            assert batch is not None
            # Column attributes are loaded by the SELECT and survive detach
            # (close does not expire), so callers read scalar fields freely.
            return batch

    def batch_document_statuses(self, batch_id: uuid.UUID) -> dict[uuid.UUID, str]:
        """The child-table ledger: {document_id -> terminal status}."""
        with self.session() as session:
            rows = session.exec(
                select(OntologyExtractionBatchDocument).where(
                    col(OntologyExtractionBatchDocument.batch_id) == batch_id
                )
            ).all()
            return {row.document_id: row.status for row in rows}

    def pending_after_resume(self, batch_id: uuid.UUID) -> set[uuid.UUID]:
        """Documents a resume would re-attempt: the batch's selected scope minus
        the documents whose ledger row is succeeded/skipped (failed docs stay
        pending)."""
        from backend.modules.ontology.extraction_batch.runner import _done_document_ids
        from backend.modules.ontology.extraction_batch.scope import resolve_batch_scope

        with self.session() as session:
            batch = session.get(OntologyExtractionBatch, batch_id)
            assert batch is not None
            resolved = resolve_batch_scope(
                session,
                project_id=batch.project_id,
                tenant_id=batch.tenant_id,
                scope_kind=batch.scope_kind,
                document_ids=[uuid.UUID(str(d)) for d in (batch.document_ids or [])],
            )
            done = _done_document_ids(session, batch_id)
        return {doc_id for doc_id in resolved if doc_id not in done}

    def set_status(self, batch_id: uuid.UUID, status: str) -> None:
        with self.session() as session:
            batch = session.get(OntologyExtractionBatch, batch_id)
            assert batch is not None
            batch.status = status
            session.add(batch)
            session.commit()

    def set_config(self, batch_id: uuid.UUID, config: dict) -> None:
        """Simulate a mid-run operator PATCH: rewrite the batch's config row
        (the runner re-reads it every wave)."""
        with self.session() as session:
            batch = session.get(OntologyExtractionBatch, batch_id)
            assert batch is not None
            batch.config = config
            session.add(batch)
            session.commit()

    def cleanup(self) -> None:
        with self.session() as session:
            session.execute(
                delete(OntologyExtractionBatchDocument).where(
                    col(OntologyExtractionBatchDocument.tenant_id) == self.tenant_id
                )
            )
            session.execute(
                delete(OntologyExtractionBatch).where(
                    col(OntologyExtractionBatch.project_id) == self.project_id
                )
            )
            session.execute(
                delete(AssetGraphExecution).where(
                    col(AssetGraphExecution.tenant_id) == self.tenant_id
                )
            )
            if self._doc_ids:
                session.execute(
                    delete(DynamicPartitionKey).where(
                        col(DynamicPartitionKey.partition_key).in_([str(d) for d in self._doc_ids])
                    )
                )
            session.execute(delete(Document).where(col(Document.project_id) == self.project_id))
            session.execute(delete(Project).where(col(Project.id) == self.project_id))
            session.execute(delete(User).where(col(User.id) == self.user_id))
            session.execute(
                delete(RoleDefinition).where(col(RoleDefinition.tenant_id) == self.tenant_id)
            )
            session.execute(delete(Tenant).where(col(Tenant.id) == self.tenant_id))
            session.commit()


@pytest.fixture
def world(engine: Engine, monkeypatch) -> Iterator[CommittedWorld]:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
    created = CommittedWorld(engine)
    try:
        # A batch runs as the person who started it.
        with acting_as(created.user_id, created.tenant_id):
            yield created
    finally:
        created.cleanup()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
