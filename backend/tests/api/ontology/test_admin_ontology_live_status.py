"""Admin ontology live-status endpoint tests.

Covers the payload shape, admin scoping, tenant NULL-inclusive counting, the
statement budget (the endpoint exists to be polled every few seconds, so its
query count is a contract), and batch lifecycle visibility through the
endpoint.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

from backend.api.admin_ontology.live_status import build_live_status
from backend.api.deps import verify_project_access
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction

pytestmark = pytest.mark.integration

_BASE = "/api/admin/ontology/status"
_BATCHES = "/api/admin/ontology/extraction-batches"

_NOW = datetime(2026, 7, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Record enqueue calls instead of dispatching to the (absent) broker."""
    calls: list[uuid.UUID] = []

    def _record(*, batch_id: uuid.UUID) -> None:
        calls.append(batch_id)

    import backend.api.admin_ontology.extraction_batches.routes as routes

    monkeypatch.setattr(routes, "enqueue_extraction_batch", _record)
    return calls


def _entity(
    session: Session,
    project: Project,
    *,
    tenant_id: uuid.UUID | None,
    archived: bool = False,
    name: str = "Acme",
) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=tenant_id,
        entity_type="organization",
        canonical_name=name,
        archived_at=_NOW if archived else None,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _relationship(
    session: Session,
    project: Project,
    *,
    tenant_id: uuid.UUID | None,
    from_entity: Entity,
    to_entity: Entity,
) -> EntityRelationship:
    relationship = EntityRelationship(
        project_id=project.id,
        tenant_id=tenant_id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="related_to",
    )
    session.add(relationship)
    session.commit()
    return relationship


def _run(
    session: Session,
    project: Project,
    *,
    tenant_id: uuid.UUID | None,
    status: str = "completed",
    started_at: datetime = _NOW,
    completed_at: datetime | None = None,
) -> OntologyProjectionRun:
    run = OntologyProjectionRun(
        project_id=project.id,
        tenant_id=tenant_id,
        source_asset_kind="document",
        source_asset_id=uuid.uuid4(),
        projector_id="ontology.document.entities",
        write_scope="document-entities",
        status=status,
        started_at=started_at,
        completed_at=completed_at,
    )
    session.add(run)
    session.commit()
    return run


def _doc(session: Session, project: Project) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="live-status-doc",
        source_path=f"/docs/{uuid.uuid4().hex}.txt",
        mime_type="text/plain",
        kind="text",
        processing_status="complete",
        chunk_count=2,
    )
    session.add(document)
    session.commit()
    return document


def test_live_status_shape_and_counts(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _doc(db_session, project)
    tenant_entity = _entity(db_session, project, tenant_id=project.tenant_id, name="Tenant Org")
    legacy_entity = _entity(db_session, project, tenant_id=None, name="Legacy Org")
    _entity(db_session, project, tenant_id=project.tenant_id, archived=True, name="Gone")
    _relationship(
        db_session,
        project,
        tenant_id=project.tenant_id,
        from_entity=tenant_entity,
        to_entity=legacy_entity,
    )
    _run(db_session, project, tenant_id=project.tenant_id, status="running")
    _run(
        db_session,
        project,
        tenant_id=project.tenant_id,
        status="completed",
        started_at=_NOW - timedelta(minutes=10),
        completed_at=_NOW - timedelta(minutes=9),
    )
    _run(
        db_session,
        project,
        tenant_id=project.tenant_id,
        status="completed",
        started_at=_NOW - timedelta(minutes=5),
        completed_at=_NOW - timedelta(minutes=4),
    )

    response = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "project_id",
        "batch",
        "queue",
        "runs",
        "tabular_materializations",
        "graph",
        "funnel",
        "generated_at",
    }
    assert body["project_id"] == str(project.id)
    assert body["batch"] is None
    # The funnel aggregate is opt-in; the default poll payload omits it.
    assert body["funnel"] is None
    assert body["generated_at"] is not None

    # Queue health is the single-CTE helper payload.
    assert body["queue"]["eligible_documents"] == 1
    assert body["queue"]["documents_without_execution"] == 1

    # Runs: one running, latest completed_at is the newest completion.
    assert body["runs"]["running"] == 1
    assert body["tabular_materializations"] == {
        "queued": 0,
        "running": 0,
        "stalled": 0,
        "latest_updated_at": None,
    }
    assert body["runs"]["latest_started_at"] is not None
    latest_completed = datetime.fromisoformat(body["runs"]["latest_completed_at"])
    assert latest_completed.replace(tzinfo=timezone.utc) == _NOW - timedelta(minutes=4)

    # Source rows do not describe a completed network build.
    assert body["graph"]["entities"] is None
    assert body["graph"]["relationships"] is None


def test_live_status_requires_auth(client: TestClient, project: Project) -> None:
    response = client.get(_BASE, params={"project_id": str(project.id)})
    assert response.status_code == 401


def test_live_status_exposes_tabular_queue_and_stalled_lease(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "name", "type": "TEXT"}],
    )
    db_session.add(table)
    db_session.flush()
    now = datetime.now(timezone.utc)
    for version, status, lease_expires_at in (
        (1, "queued", None),
        (2, "running", now + timedelta(minutes=5)),
        (3, "running", now - timedelta(minutes=5)),
    ):
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=version,
            status="active",
            name=f"Roster mapping {version}",
            schema_fingerprint="fixture",
            mapping_config={"entity_type": "person"},
        )
        db_session.add(mapping)
        db_session.flush()
        db_session.add(
            TabularOntologyMaterializationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                schema_fingerprint="fixture",
                status=status,
                stage="queued" if status == "queued" else "projecting_entities",
                lease_expires_at=lease_expires_at,
            )
        )
    db_session.commit()

    response = admin_client.get(_BASE, params={"project_id": str(project.id)})

    assert response.status_code == 200, response.text
    status = response.json()["tabular_materializations"]
    assert status["queued"] == 1
    assert status["running"] == 2
    assert status["stalled"] == 1
    assert status["latest_updated_at"] is not None


def test_live_status_hides_project_from_non_member(
    user_client: TestClient, project: Project
) -> None:
    response = user_client.get(_BASE, params={"project_id": str(project.id)})
    # Capability denial follows the project's anti-enumeration contract.
    assert response.status_code == 404


def test_live_status_unknown_project_404(admin_client: TestClient) -> None:
    response = admin_client.get(_BASE, params={"project_id": str(uuid.uuid4())})
    assert response.status_code == 404


def test_live_status_tenant_null_inclusive_counting(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Rows stamped with the project's tenant AND legacy NULL-tenant rows both
    count; rows carrying a different tenant do not."""
    other_tenant = uuid.uuid4()
    a = _entity(db_session, project, tenant_id=project.tenant_id, name="A")
    b = _entity(db_session, project, tenant_id=None, name="B")
    foreign = _entity(db_session, project, tenant_id=other_tenant, name="C")
    foreign_peer = _entity(db_session, project, tenant_id=other_tenant, name="D")
    _relationship(db_session, project, tenant_id=None, from_entity=a, to_entity=b)
    _relationship(
        db_session,
        project,
        tenant_id=other_tenant,
        from_entity=foreign,
        to_entity=foreign_peer,
    )
    _run(db_session, project, tenant_id=None, status="running")
    _run(db_session, project, tenant_id=other_tenant, status="running")

    response = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["graph"]["entities"] is None
    assert body["graph"]["relationships"] is None
    assert body["runs"]["running"] == 1


def test_live_status_query_budget(db_session: Session, project: Project, admin_user: User) -> None:
    """The endpoint is polled every few seconds, so its statement count is a
    contract: project access (1) + batch (1) + queue CTE (1) + run liveness
    (1) + tabular materialization liveness (1) + up to two branch-scoped
    network snapshot lookups = 7 statements."""
    auth_user = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
    )
    # Cold identity map so the access check pays its real query cost.
    project_id = project.id
    db_session.expire_all()

    statements: list[str] = []

    def _record(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", _record)
    try:
        verified = verify_project_access(db_session, project_id, auth_user)
        build_live_status(db_session, project=verified)
    finally:
        event.remove(connection, "before_cursor_execute", _record)

    assert 0 < len(statements) <= 7, (
        f"live status executed {len(statements)} statements:\n" + "\n\n".join(statements)
    )


def _stamped_run(
    session: Session,
    project: Project,
    *,
    source_asset_id: uuid.UUID,
    started_at: datetime,
    records_extracted: int,
    records_parsed: int,
    entities_bound: int,
    entities_unbound: int,
    relations_parsed: int,
    edges_created: int,
) -> OntologyProjectionRun:
    run = OntologyProjectionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind="document",
        source_asset_id=source_asset_id,
        projector_id="ontology.document.entities",
        write_scope="document-entities",
        status="completed",
        started_at=started_at,
        completed_at=started_at + timedelta(seconds=5),
        records_extracted=records_extracted,
        records_parsed=records_parsed,
        entities_bound=entities_bound,
        entities_unbound=entities_unbound,
        relations_parsed=relations_parsed,
        edges_created=edges_created,
    )
    session.add(run)
    session.commit()
    return run


def test_live_status_include_funnel_sums_latest_run_per_document(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """``include_funnel=1`` sums the stamped funnel ints of each document's
    LATEST stamped run: a re-extraction replaces, never double-counts."""
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    # doc_a: an older run superseded by a newer one.
    _stamped_run(
        db_session,
        project,
        source_asset_id=doc_a,
        started_at=_NOW - timedelta(hours=2),
        records_extracted=100,
        records_parsed=90,
        entities_bound=80,
        entities_unbound=10,
        relations_parsed=50,
        edges_created=40,
    )
    _stamped_run(
        db_session,
        project,
        source_asset_id=doc_a,
        started_at=_NOW - timedelta(hours=1),
        records_extracted=10,
        records_parsed=9,
        entities_bound=7,
        entities_unbound=2,
        relations_parsed=5,
        edges_created=4,
    )
    _stamped_run(
        db_session,
        project,
        source_asset_id=doc_b,
        started_at=_NOW - timedelta(minutes=30),
        records_extracted=6,
        records_parsed=6,
        entities_bound=5,
        entities_unbound=1,
        relations_parsed=3,
        edges_created=2,
    )
    # Unstamped runs (no funnel columns) never contribute.
    _run(db_session, project, tenant_id=project.tenant_id, status="completed")

    response = admin_client.get(
        _BASE, params={"project_id": str(project.id), "include_funnel": "1"}
    )
    assert response.status_code == 200, response.text
    funnel = response.json()["funnel"]
    assert funnel == {
        "documents": 2,
        "records_extracted": 16,
        "records_parsed": 15,
        "entities_bound": 12,
        "entities_unbound": 3,
        "relations_parsed": 8,
        "edges_created": 6,
    }


def test_live_status_query_budget_with_funnel(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """``include_funnel`` adds exactly one aggregate statement (8 total)."""
    auth_user = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
    )
    project_id = project.id
    db_session.expire_all()

    statements: list[str] = []

    def _record(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", _record)
    try:
        verified = verify_project_access(db_session, project_id, auth_user)
        build_live_status(db_session, project=verified, include_funnel=True)
    finally:
        event.remove(connection, "before_cursor_execute", _record)

    assert 0 < len(statements) <= 8, (
        f"live status with funnel executed {len(statements)} statements:\n"
        + "\n\n".join(statements)
    )


def test_live_status_batch_lifecycle_visibility(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """queued -> paused -> queued -> cancelled, all visible via the endpoint."""

    def current_batch() -> dict:
        response = admin_client.get(_BASE, params={"project_id": str(project.id)})
        assert response.status_code == 200, response.text
        batch = response.json()["batch"]
        assert batch is not None
        return batch

    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
    configure_document_extraction(db_session, _doc(db_session, project))
    db_session.commit()
    created = admin_client.post(_BATCHES, json={"project_id": str(project.id), "scope_kind": "all"})
    assert created.status_code == 202, created.text
    batch_id = created.json()["id"]

    batch = current_batch()
    assert batch["id"] == batch_id
    assert batch["status"] == "queued"
    # The serializer is the batch endpoints' ExtractionBatchRead: derived
    # progress fields ride along.
    assert {"progress", "throughput_per_min", "eta_seconds"} <= set(batch)

    assert admin_client.post(f"{_BATCHES}/{batch_id}/pause").status_code == 200
    assert current_batch()["status"] == "paused"

    assert admin_client.post(f"{_BATCHES}/{batch_id}/resume").status_code == 200
    assert current_batch()["status"] == "queued"

    assert admin_client.post(f"{_BATCHES}/{batch_id}/cancel").status_code == 200
    # Terminal batches still surface as the most recent batch.
    settled = current_batch()
    assert settled["id"] == batch_id
    assert settled["status"] == "cancelled"


def test_live_status_prefers_non_terminal_over_newer_terminal(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """An older paused batch outranks a newer completed one."""
    from backend.models.knowledge.ontology_extraction_batches import (
        OntologyExtractionBatch,
    )

    paused = OntologyExtractionBatch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="all",
        status="paused",
        created_at=_NOW - timedelta(hours=2),
    )
    completed = OntologyExtractionBatch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="all",
        status="completed",
        created_at=_NOW - timedelta(hours=1),
    )
    db_session.add(paused)
    db_session.add(completed)
    db_session.commit()

    response = admin_client.get(_BASE, params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    batch = response.json()["batch"]
    assert batch is not None
    assert batch["id"] == str(paused.id)
    assert batch["status"] == "paused"
