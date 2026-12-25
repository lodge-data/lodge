"""Integration tests for GET /ontology/tabular/mappings/{id}/runs."""

from __future__ import annotations

import inspect
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.ontology.projection.materialization_run_kind as run_kind
from backend.api.tabular_ontology import mappings as mappings_api
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.projectors.entity import TABULAR_ENTITY_PROJECTOR_KEY

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.mark.parametrize(
    "handler",
    [
        mappings_api.list_project_tabular_materialization_runs,
        mappings_api.list_tabular_ontology_mappings,
        mappings_api.get_tabular_ontology_mapping,
        mappings_api.materialize_tabular_mapping,
        mappings_api.get_tabular_materialization_run,
        mappings_api.cancel_tabular_materialization_run,
        mappings_api.list_tabular_mapping_runs,
    ],
)
def test_sync_database_handlers_run_in_fastapi_threadpool(handler: object) -> None:
    assert not inspect.iscoroutinefunction(handler)


def _make_table_and_mapping(
    session: Session, project: Project
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Crypto Observations",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "coin_id", "type": "TEXT"}],
    )
    session.add(table)
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="fixture mapping",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "cryptocurrency"},
    )
    session.add(mapping)
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def _seed_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    table: DataTable,
    project: Project,
    started_at: datetime,
    entity_count: int = 0,
    relationship_count: int = 0,
    status: str = "completed",
) -> None:
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status=status,
        started_at=started_at,
        entity_count=entity_count,
        relationship_count=relationship_count,
    )
    session.add(run)
    session.commit()


def test_returns_runs_newest_first(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)
    base = datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc)
    _seed_run(
        db_session,
        mapping=mapping,
        table=table,
        project=project,
        started_at=base,
        entity_count=10,
    )
    _seed_run(
        db_session,
        mapping=mapping,
        table=table,
        project=project,
        started_at=base + timedelta(minutes=5),
        entity_count=20,
    )
    _seed_run(
        db_session,
        mapping=mapping,
        table=table,
        project=project,
        started_at=base + timedelta(minutes=10),
        entity_count=30,
    )

    response = admin_client.get(f"/api/ontology/tabular/mappings/{mapping.id}/runs?limit=5")

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 3
    counts = [row["entity_count"] for row in body]
    assert counts == [30, 20, 10], "newest first"


def test_project_run_list_includes_source_labels_and_progress(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="running",
        stage="persisting_entities",
        rows_processed=240,
        rows_total=1000,
        entity_count=200,
        relationship_count=30,
        started_at=datetime(2026, 8, 24, 3, 0, tzinfo=timezone.utc),
    )
    db_session.add(run)
    db_session.commit()

    response = admin_client.get(f"/api/projects/{project.id}/ontology/tabular/materialization-runs")

    assert response.status_code == 200, response.text
    [body] = [row for row in response.json() if row["id"] == str(run.id)]
    assert body["mapping_name"] == mapping.name
    assert body["datatable_name"] == table.display_name
    assert body["stage"] == "persisting_entities"
    assert body["rows_processed"] == 240
    assert body["rows_total"] == 1000
    assert body["health"]["phase"] == "running"
    started_at = datetime.fromisoformat(body["started_at"].replace("Z", "+00:00"))
    assert started_at == datetime(2026, 8, 24, 3, 0, tzinfo=timezone.utc)


def test_project_run_list_does_not_cross_projects(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)
    _seed_run(
        db_session,
        mapping=mapping,
        table=table,
        project=project,
        started_at=datetime(2026, 8, 23, tzinfo=timezone.utc),
    )
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        description="",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.commit()
    other_table, other_mapping = _make_table_and_mapping(db_session, other_project)
    _seed_run(
        db_session,
        mapping=other_mapping,
        table=other_table,
        project=other_project,
        started_at=datetime(2026, 8, 24, tzinfo=timezone.utc),
    )

    response = admin_client.get(f"/api/projects/{project.id}/ontology/tabular/materialization-runs")

    assert response.status_code == 200, response.text
    assert {row["mapping_id"] for row in response.json()} == {str(mapping.id)}


def test_queued_runs_report_their_place_in_the_shared_queue(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Another tenant's backlog counts toward the position but is never listed."""

    now = datetime.now(timezone.utc)
    other_tenant_project = Project(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Another tenant",
        description="",
        owner_id=project.owner_id,
    )
    db_session.add(other_tenant_project)
    db_session.commit()

    def queued(owner: Project, minutes_ago: int, status: str = "queued") -> uuid.UUID:
        table, mapping = _make_table_and_mapping(db_session, owner)
        run = TabularOntologyMaterializationRun(
            id=uuid.uuid4(),
            tenant_id=owner.tenant_id,
            project_id=owner.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="fixture",
            status=status,
            started_at=now - timedelta(minutes=minutes_ago),
            created_at=now - timedelta(minutes=minutes_ago),
            dispatch_expires_at=now + timedelta(minutes=2),
        )
        db_session.add(run)
        db_session.commit()
        return run.id

    other_backlog = [queued(other_tenant_project, 60 - minute) for minute in range(2)]
    first = queued(project, 30)
    second = queued(project, 20)
    completed = queued(project, 90, status="completed")

    response = admin_client.get(f"/api/projects/{project.id}/ontology/tabular/materialization-runs")

    assert response.status_code == 200, response.text
    positions = {row["id"]: row["queue_position"] for row in response.json()}
    assert set(positions) == {str(first), str(second), str(completed)}
    # Neither tenant has been served: the other tenant's older backlog leads,
    # and the two tenants alternate from there.
    assert positions == {str(first): 1, str(second): 3, str(completed): None}
    assert not {str(run_id) for run_id in other_backlog} & set(positions)

    single = admin_client.get(f"/api/ontology/tabular/materialization-runs/{first}")
    assert single.status_code == 200, single.text
    assert single.json()["queue_position"] == 1


def test_admin_can_cancel_queued_materialization(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="queued",
        stage="queued",
    )
    db_session.add(run)
    db_session.commit()

    response = admin_client.post(f"/api/ontology/tabular/materialization-runs/{run.id}/cancel")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["stage"] == "cancelled"
    assert body["cancel_requested_at"] is not None
    assert body["completed_at"] is not None


def test_completed_graph_run_exposes_and_cancels_active_property_index(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)
    graph_run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="completed",
        stage="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add(graph_run)
    db_session.flush()
    index_run = TabularOntologyPropertyIndexRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        materialization_run_id=graph_run.id,
        status="running",
        stage="indexing_properties",
        rows_processed=20,
        rows_total=100,
    )
    db_session.add(index_run)
    db_session.commit()

    response = admin_client.get(f"/api/ontology/tabular/materialization-runs/{graph_run.id}")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    assert response.json()["property_index"]["status"] == "running"
    assert response.json()["property_index"]["rows_processed"] == 20

    cancelled = admin_client.post(
        f"/api/ontology/tabular/materialization-runs/{graph_run.id}/cancel"
    )

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "completed"
    assert cancelled.json()["property_index"]["cancel_requested_at"] is not None


def test_materialize_queues_committed_run_and_keeps_inference_opt_in(
    admin_client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _table, mapping = _make_table_and_mapping(db_session, project)
    dispatched: list[tuple[uuid.UUID, bool]] = []

    def record_dispatch(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None) -> None:
        assert project_branch_id is None
        with session_factory() as session:
            run = session.get(TabularOntologyMaterializationRun, run_id)
            assert run is not None
        dispatched.append(
            (
                run_id,
                bool(run.execution_options.get("include_inferred_relationships")),
            )
        )

    monkeypatch.setattr(run_kind, "dispatch_materialization_run", record_dispatch)

    default_response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize",
        json={},
    )
    active_response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize",
        json={},
    )
    default_run = db_session.get(
        TabularOntologyMaterializationRun,
        uuid.UUID(default_response.json()["id"]),
    )
    assert default_run is not None
    default_run.status = "completed"
    default_run.completed_at = datetime.now(timezone.utc)
    db_session.add(default_run)
    db_session.commit()
    repeated_response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize",
        json={},
    )
    inferred_response = admin_client.post(
        f"/api/ontology/tabular/mappings/{mapping.id}/materialize",
        json={"include_inferred_relationships": True},
    )

    assert default_response.status_code == 200, default_response.text
    assert active_response.status_code == 200, active_response.text
    assert active_response.json()["id"] == default_response.json()["id"]
    assert repeated_response.status_code == 200, repeated_response.text
    assert inferred_response.status_code == 200, inferred_response.text
    assert default_response.json()["status"] == "queued"
    assert repeated_response.json()["id"] == default_response.json()["id"]
    assert repeated_response.json()["status"] == "completed"
    assert inferred_response.json()["status"] == "queued"
    assert dispatched == [
        (uuid.UUID(default_response.json()["id"]), False),
        (uuid.UUID(inferred_response.json()["id"]), True),
    ]


def test_returns_mapping_by_id(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)

    response = admin_client.get(f"/api/ontology/tabular/mappings/{mapping.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(mapping.id)
    assert body["datatable_id"] == str(table.id)
    assert body["mapping_config"]["entity_type"] == "cryptocurrency"


def test_list_mappings_includes_projector_status(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _table, mapping = _make_table_and_mapping(db_session, project)

    response = admin_client.get(f"/api/projects/{project.id}/ontology/tabular/mappings")

    assert response.status_code == 200, response.text
    rows = response.json()
    [body] = [row for row in rows if row["id"] == str(mapping.id)]
    status = body["projector_status"]
    assert status["projector_key"] == TABULAR_ENTITY_PROJECTOR_KEY
    assert status["projector_id"] == f"{TABULAR_ENTITY_PROJECTOR_KEY}:{mapping.id}"
    assert status["graph_eligible"] is False
    assert "identity_columns" in status["missing_required_fields"]


def test_get_mapping_by_id_returns_404_for_unknown_mapping(
    admin_client: TestClient,
) -> None:
    response = admin_client.get(f"/api/ontology/tabular/mappings/{uuid.uuid4()}")
    assert response.status_code == 404


def test_get_mapping_by_id_includes_projector_readiness(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Accounts",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "name", "type": "TEXT"},
            {"name": "updated_at", "type": "TEXT"},
        ],
        row_count=42,
    )
    db_session.add(table)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="account",
            display_name="Account",
            properties=[],
        )
    )
    mapping_config = {
        "entity_type": "account",
        "display_name": "Account",
        "identity_columns": ["account_id"],
        "name_column": "name",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "latest_per_identity",
        "latest_recency_column": "updated_at",
    }
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Accounts mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=mapping_config,
    )
    policy = OntologyProjectionPolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
        mode="manual",
        stage_order=list(DEFAULT_PROJECTION_STAGE_ORDER),
    )
    db_session.add(mapping)
    db_session.add(policy)
    db_session.commit()
    _seed_run(
        db_session,
        mapping=mapping,
        table=table,
        project=project,
        started_at=datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc),
        entity_count=7,
    )

    response = admin_client.get(f"/api/ontology/tabular/mappings/{mapping.id}")

    assert response.status_code == 200, response.text
    status = response.json()["projector_status"]
    assert status["projector_key"] == TABULAR_ENTITY_PROJECTOR_KEY
    assert status["policy_mode"] == "manual"
    assert status["dispatches_on_event"] is False
    assert status["identity_columns"] == ["account_id"]
    assert status["aggregation"] == "latest_per_identity"
    assert status["schema_current"] is True
    assert status["missing_required_fields"] == []
    assert status["validation_errors"] == []
    assert status["graph_eligible"] is True
    assert status["preview_entity_count"] == 42
    assert status["preview_entity_count_is_upper_bound"] is True
    assert status["source_materialization_id"] is None
    assert status["last_run"]["entity_count"] == 7


def test_get_mapping_by_id_includes_relationship_projector_status(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Account Contacts",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "contact_id", "type": "TEXT"},
        ],
        row_count=42,
    )
    db_session.add(table)
    target_mapping_id = uuid.uuid4()
    mapping_config = {
        "entity_type": "contact",
        "display_name": "Contact",
        "identity_columns": ["contact_id"],
        "name_column": "contact_id",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "works_at",
                "source_columns": ["account_id"],
                "target_mapping_id": str(target_mapping_id),
                "target_identity_columns": ["account_id"],
                "target_entity_type": "account",
            }
        ],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
    }
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Account contacts mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=mapping_config,
    )
    db_session.add(mapping)
    db_session.commit()
    _seed_run(
        db_session,
        mapping=mapping,
        table=table,
        project=project,
        started_at=datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc),
        entity_count=42,
        relationship_count=7,
    )

    response = admin_client.get(f"/api/ontology/tabular/mappings/{mapping.id}")

    assert response.status_code == 200, response.text
    status = response.json()["projector_status"]
    assert status["relationship_mapping_count"] == 1
    [relationship_projector] = status["relationship_projectors"]
    assert relationship_projector["projector_key"] == TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY
    assert relationship_projector["projector_id"] == tabular_relationship_projector_id(mapping.id)
    assert relationship_projector["projection_stage"] == "deterministic_relationship_projection"
    assert relationship_projector["relationship_type"] == "works_at"
    assert relationship_projector["source_columns"] == ["account_id"]
    assert relationship_projector["target_mapping_id"] == str(target_mapping_id)
    assert relationship_projector["target_identity_columns"] == ["account_id"]
    assert relationship_projector["target_entity_type"] == "account"
    assert relationship_projector["preview_relationship_count"] == 42
    assert relationship_projector["preview_relationship_count_is_upper_bound"] is True
    assert relationship_projector["stale_cleanup_scope"] == tabular_relationship_write_scope(
        mapping.id
    )
    assert relationship_projector["graph_diff_summary"] == {
        "last_run_relationship_count": 7,
        "cleanup_scope": tabular_relationship_write_scope(mapping.id),
    }


def test_get_mapping_by_id_requires_admin(
    client: TestClient, db_session: Session, project: Project
) -> None:
    _table, mapping = _make_table_and_mapping(db_session, project)
    response = client.get(f"/api/ontology/tabular/mappings/{mapping.id}")
    assert response.status_code in (401, 403)


def test_respects_limit(admin_client: TestClient, db_session: Session, project: Project) -> None:
    table, mapping = _make_table_and_mapping(db_session, project)
    base = datetime(2026, 5, 8, 10, 0, tzinfo=timezone.utc)
    for i in range(7):
        _seed_run(
            db_session,
            mapping=mapping,
            table=table,
            project=project,
            started_at=base + timedelta(minutes=i),
            entity_count=i,
        )

    response = admin_client.get(f"/api/ontology/tabular/mappings/{mapping.id}/runs?limit=3")

    assert response.status_code == 200, response.text
    assert len(response.json()) == 3


def test_returns_404_for_unknown_mapping(admin_client: TestClient) -> None:
    response = admin_client.get(f"/api/ontology/tabular/mappings/{uuid.uuid4()}/runs")
    assert response.status_code == 404


def test_requires_admin(client: TestClient, db_session: Session, project: Project) -> None:
    _table, mapping = _make_table_and_mapping(db_session, project)
    response = client.get(f"/api/ontology/tabular/mappings/{mapping.id}/runs")
    assert response.status_code in (401, 403)
