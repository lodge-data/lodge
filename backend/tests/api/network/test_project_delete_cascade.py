"""Regression: ``DELETE /api/projects/{id}`` cascades through every
child table.

Before migration 0097 the FK from each project-scoped child table to
``projects.id`` was ``NO ACTION``, so the API call returned 500 the
moment a project had any conversations, documents, datatables, etc.
This file pins the cascade so a row-creating regression in any of the
covered tables surfaces here, not in production logs.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity, EntityRelationship, OntologySchema
from backend.models.knowledge.hive_raw_envelopes import HiveRawEnvelope
from backend.models.knowledge.identity_resolution_identity import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network import NetworkWorkspace
from backend.modules.permissions.members import add_member
from backend.tests.support.claim_coverage_triggers import install_claim_coverage_triggers

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    """Match test_projects_access — fakeredis per test so the auth
    token mint doesn't trip ``Event loop is closed``."""
    return async_redis


def _seed_full_project(session: Session, project: Project, owner: User) -> dict[str, uuid.UUID]:
    """Create one row in every project-scoped child table the cascade
    must walk. Returns a map of table_name -> row id so the post-delete
    assertions can re-query and confirm removal."""

    tenant = project.tenant_id

    document = Document(
        title="cascade-test.txt",
        source_path="/cascade-test.txt",
        mime_type="text/plain",
        project_id=project.id,
        tenant_id=tenant,
    )
    session.add(document)
    session.flush()

    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        content="hello",
        token_count=1,
        tenant_id=tenant,
    )
    session.add(chunk)

    datatable = DataTable(
        project_id=project.id,
        display_name="cascade-table",
        pg_table_name=f"data_{uuid.uuid4().hex[:8]}_cascade",
        columns=[],
        row_count=0,
        tenant_id=tenant,
    )
    session.add(datatable)

    conversation = Conversation(
        project_id=project.id,
        user_id=owner.id,
        title="cascade-chat",
        tenant_id=tenant,
    )
    session.add(conversation)
    session.flush()

    message = Message(
        conversation_id=conversation.id,
        role="user",
        content="hi",
        tenant_id=tenant,
    )
    session.add(message)

    entity = Entity(
        project_id=project.id,
        entity_type="person",
        canonical_name="Cascade Test",
        tenant_id=tenant,
    )
    session.add(entity)
    session.flush()

    entity_b = Entity(
        project_id=project.id,
        entity_type="organization",
        canonical_name="Cascade Org",
        tenant_id=tenant,
    )
    session.add(entity_b)
    session.flush()

    relationship = EntityRelationship(
        project_id=project.id,
        from_entity_id=entity.id,
        to_entity_id=entity_b.id,
        relationship_type="works_at",
        tenant_id=tenant,
    )
    session.add(relationship)

    ontology = OntologySchema(project_id=project.id, tenant_id=tenant)
    session.add(ontology)

    raw_envelope = HiveRawEnvelope(
        tenant_id=tenant,
        project_id=project.id,
        observer="cascade-camera",
        message_id=uuid.uuid4(),
        modality="camera",
        topic="hive/obs/cascade-camera/tracklets",
        captured_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
        received_at=datetime(2026, 8, 21, tzinfo=timezone.utc),
        content_hash="a" * 64,
        signing_key_fingerprint="b" * 64,
        size_bytes=1,
        blob_key=f"internal/hive/raw/{project.id}/cascade.json",
        initial_disposition="accepted",
    )
    session.add(raw_envelope)

    network_workspace = NetworkWorkspace(
        project_id=project.id,
        name="cascade-network",
        source_type="entities",
        tenant_id=tenant,
    )
    session.add(network_workspace)

    pipeline_run = PipelineRun(
        project_id=project.id,
        pipeline_type="cascade-test",
        tenant_id=tenant,
    )
    session.add(pipeline_run)
    session.flush()

    audit = PipelineAuditEntry(
        run_id=pipeline_run.id,
        item_id="x",
        action="noop",
        tenant_id=tenant,
    )
    session.add(audit)

    event = DomainEvent(
        verb="cascade.test",
        actor_id=owner.id,
        project_id=project.id,
        payload={},
        tenant_id=tenant,
    )
    session.add(event)

    session.commit()

    return {
        "documents": document.id,
        "document_chunks": chunk.id,
        "data_tables": datatable.id,
        "conversations": conversation.id,
        "messages": message.id,
        "entities": entity.id,
        "entity_relationships": relationship.id,
        "ontology_schemas": ontology.id,
        "hive_raw_envelopes": raw_envelope.id,
        "network_workspaces": network_workspace.id,
        "pipeline_runs": pipeline_run.id,
        "pipeline_audit": audit.id,
        "domain_events": event.id,
    }


def test_delete_project_with_full_child_set_cascades(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The original bug: a project with any project-scoped child row
    returned 500 on DELETE. Seed one row in every cascading table and
    confirm the API returns 204 + every row is gone."""
    add_member(db_session, project_id=project.id, user_id=admin_user.id, role="admin")
    db_session.commit()

    purged_blob_keys: list[str] = []

    def record_blob_purge(keys) -> int:
        purged_blob_keys.extend(keys)
        return len(purged_blob_keys)

    from types import SimpleNamespace

    from backend.api.deps import get_session
    from backend.workers.operations import project_deletions as worker

    queued = []
    monkeypatch.setattr(worker.run_project_deletion, "send", queued.append)
    monkeypatch.setattr(worker.runtime, "get_session", get_session)
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=lambda key: record_blob_purge([key])),
    )

    seeded = _seed_full_project(db_session, project, admin_user)
    project_id = project.id
    domain_event_id = seeded.pop("domain_events")

    res = admin_client.delete(f"/api/projects/{project_id}")
    assert res.status_code == 202, res.text
    assert queued == [res.json()["id"]]
    worker.run_project_deletion.fn(queued[0])
    status = admin_client.get(f"/api/projects/deletions/{queued[0]}")
    assert status.json()["status"] == "succeeded", status.text

    # The DELETE ran in a separate session inside the API; expire our
    # fixture session so the next ORM read goes to the DB rather than
    # returning the seeded objects from the identity map.
    db_session.expire_all()

    table_to_model = {
        "documents": Document,
        "document_chunks": DocumentChunk,
        "data_tables": DataTable,
        "conversations": Conversation,
        "messages": Message,
        "entities": Entity,
        "entity_relationships": EntityRelationship,
        "ontology_schemas": OntologySchema,
        "hive_raw_envelopes": HiveRawEnvelope,
        "network_workspaces": NetworkWorkspace,
        "pipeline_runs": PipelineRun,
        "pipeline_audit": PipelineAuditEntry,
    }
    for table, row_id in seeded.items():
        model = table_to_model[table]
        assert db_session.get(model, row_id) is None, (
            f"{table} row {row_id} survived project delete"
        )
    assert f"internal/hive/raw/{project_id}/cascade.json" in purged_blob_keys

    # The audit event must survive (project_id NULLed by SET NULL).
    surviving = db_session.get(DomainEvent, domain_event_id)
    assert surviving is not None
    assert surviving.project_id is None
    assert surviving.verb == "cascade.test"


def _seed_claim_coverage_inputs(session: Session, project: Project, owner: User) -> None:
    """An entity from a projection run carrying a valid identifier claim that a
    subject rule assigns: the project delete cascades DELETEs and SET NULL
    updates through every claim-coverage trigger path."""

    tenant = project.tenant_id
    run = OntologyProjectionRun(
        tenant_id=tenant,
        project_id=project.id,
        source_asset_kind="entity",
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="project_delete_cascade",
        write_scope=f"test:{uuid.uuid4()}",
    )
    namespace = IdentityNamespace(
        tenant_id=tenant, name=f"ns_{uuid.uuid4().hex[:8]}", display_name="Players"
    )
    session.add_all([run, namespace])
    session.flush()
    entity = Entity(
        project_id=project.id,
        entity_type="player",
        canonical_name="Coverage Player",
        tenant_id=tenant,
        projection_run_id=run.id,
    )
    session.add(entity)
    session.flush()
    session.add(
        EntityIdentifierClaim(
            tenant_id=tenant,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="player",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="P-1",
            normalized_value="p-1",
            validation_status="valid",
            projection_run_id=run.id,
        )
    )
    session.flush()
    session.commit()


def _project_rows(session: Session, table: str, project_id: uuid.UUID) -> int:
    return session.execute(
        text(f"SELECT count(*) FROM {table} WHERE project_id = :p"), {"p": project_id}
    ).scalar_one()


_CLAIM_COVERAGE_TABLES = (
    "entity_resolution_claim_coverage_generations",
    "entities",
    "entity_identifier_claims",
    "ontology_projection_runs",
)


def test_delete_project_with_claim_coverage_inputs_cascades(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cascade's coverage bumps must not insert generation rows for the
    project being deleted: the FK would fail the DELETE."""
    add_member(db_session, project_id=project.id, user_id=admin_user.id, role="admin")
    install_claim_coverage_triggers(db_session)
    _seed_claim_coverage_inputs(db_session, project, admin_user)
    project_id = project.id
    for table in _CLAIM_COVERAGE_TABLES:
        assert _project_rows(db_session, table, project_id) > 0, table

    from backend.api.deps import get_session
    from backend.workers.operations import project_deletions as worker

    monkeypatch.setattr(worker.run_project_deletion, "send", lambda job_id: None)
    monkeypatch.setattr(worker.runtime, "get_session", get_session)
    res = admin_client.delete(f"/api/projects/{project_id}")
    assert res.status_code == 202, res.text
    worker.run_project_deletion.fn(res.json()["id"])
    status = admin_client.get(f"/api/projects/deletions/{res.json()['id']}")
    assert status.json()["status"] == "succeeded", status.text

    db_session.expire_all()
    assert db_session.get(Project, project_id) is None
    for table in _CLAIM_COVERAGE_TABLES:
        assert _project_rows(db_session, table, project_id) == 0, table


def test_unfiltered_coverage_bump_fails_the_project_delete(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Pins the mechanism: before migration 0613 the cascade's bump violated the FK."""
    install_claim_coverage_triggers(db_session, live_projects_only=False)
    _seed_claim_coverage_inputs(db_session, project, admin_user)

    with pytest.raises(
        IntegrityError, match="entity_resolution_claim_coverage_generations_project_id_fkey"
    ):
        with db_session.begin_nested():
            db_session.execute(text("DELETE FROM projects WHERE id = :p"), {"p": project.id})
