"""Admin API coverage for ontology projection run observability."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.admin_ontology.projection_runs.router import router as projection_runs_router
from backend.api.auth import get_current_user
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.stamping import stamp_projection_run_counts
from backend.modules.ontology.tabular_mapping.projectors.entity import TABULAR_ENTITY_PROJECTOR_KEY
from backend.tests.api.tabular.projection_run_test_helpers import (
    seed_projection_run as _seed_projection_run,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def projection_client(session_factory, admin_user) -> TestClient:
    set_session_factory(session_factory)
    app = FastAPI()
    app.include_router(projection_runs_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
        tenant_id=admin_user.tenant_id,
    )
    with TestClient(app) as client:
        yield client


@pytest.fixture
def projection_user_client(session_factory, normal_user) -> TestClient:
    set_session_factory(session_factory)
    app = FastAPI()
    app.include_router(projection_runs_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        is_admin=False,
        tenant_id=normal_user.tenant_id,
    )
    with TestClient(app) as client:
        yield client


def test_projection_runs_api_requires_admin(projection_user_client: TestClient) -> None:
    response = projection_user_client.get("/api/admin/ontology/projection-runs")

    assert response.status_code == 403


def test_admin_lists_projection_runs_with_lean_operator_context(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table, run = _seed_projection_run(db_session, project)
    # The list serves finished runs from their stamps; only a running run is
    # counted live.
    stamp_projection_run_counts(db_session, run)
    db_session.commit()

    response = projection_client.get(
        "/api/admin/ontology/projection-runs",
        params={"project_id": str(project.id), "limit": "10"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["summary"]["completed"] == 1
    assert body["next_cursor"] is None
    [item] = body["items"]
    assert item["id"] == str(run.id)
    assert item["source"]["asset_kind"] == "datatable"
    assert item["source"]["asset_id"] == str(table.id)
    assert item["source"]["label"] == "Projection Accounts"
    assert item["projector"]["projector_key"] == TABULAR_ENTITY_PROJECTOR_KEY
    assert item["projector"]["label"] == "Tabular entity projector"
    assert item["counts"]["canonical_entities"] == 1
    assert item["counts"]["canonical_relationships"] == 1
    assert item["counts"]["entity_contributions"] == 1
    assert item["counts"]["relationship_contributions"] == 1
    assert item["counts"]["property_provenance"] == 1
    assert item["counts"]["entity_profiles"] == 1
    assert item["counts"]["proposals"]["proposed"] == 1
    assert item["duration_seconds"] == 12
    assert item["stages_compact"]["entity_projection"] == "completed"
    assert item["stages_compact"]["stale_cleanup"] == "skipped"
    # Non-extraction runs never stamp a funnel: fields present, all None.
    assert set(item["funnel"]) == {
        "records_extracted",
        "records_parsed",
        "entities_bound",
        "entities_unbound",
        "relations_parsed",
        "edges_created",
    }
    assert all(value is None for value in item["funnel"].values())
    # Lean rows carry no heavy payloads.
    for heavy in ("metadata_json", "stages", "proof", "failure_samples", "write_scope"):
        assert heavy not in item


def test_projection_run_detail_returns_full_heavy_shape(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _table, run = _seed_projection_run(db_session, project)

    response = projection_client.get(f"/api/admin/ontology/projection-runs/{run.id}")

    assert response.status_code == 200, response.text
    item = response.json()
    assert item["id"] == str(run.id)
    assert item["write_scope"] == run.write_scope
    assert item["proof"]["status"] == "ready"
    assert item["proof"]["failed_invariant_names"] == []
    assert item["proof"]["missing_invariant_names"] == []
    assert "registered_projector" in item["proof"]["covered_invariant_names"]
    assert item["failure_samples"] == ["missing relationship target"]
    assert item["metadata_json"]["projection_target_asset_key"] == "tabular_ontology"
    stages = {stage["stage"]: stage for stage in item["stages"]}
    assert stages["entity_projection"]["status"] == "completed"
    assert stages["inferred_relationship_projection"]["details"]["needs_review"] == 1
    assert stages["stale_cleanup"]["message"] == "fixture cleanup not required"


def test_projection_run_detail_404_for_unknown_run(
    projection_client: TestClient,
) -> None:
    response = projection_client.get(
        f"/api/admin/ontology/projection-runs/{uuid.uuid4()}"
    )

    assert response.status_code == 404


def _seed_bare_run(
    db_session: Session,
    project: Project,
    *,
    started_at: datetime,
    status: str = "completed",
) -> OntologyProjectionRun:
    run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=uuid.uuid4(),
        trigger_kind="asset:entities",
        projector_id=f"document_entity_projector:{uuid.uuid4()}",
        write_scope=f"document_entity_projector:document:{uuid.uuid4()}",
        status=status,
        started_at=started_at,
        completed_at=started_at + timedelta(seconds=1) if status != "running" else None,
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    return run


def test_projection_runs_cursor_walk_has_no_dups_or_gaps(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    base = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    runs = [
        _seed_bare_run(db_session, project, started_at=base + timedelta(minutes=i))
        for i in range(5)
    ]
    expected_ids = [str(run.id) for run in sorted(runs, key=lambda r: r.started_at, reverse=True)]

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params = {"project_id": str(project.id), "limit": "2"}
        if cursor:
            params["cursor"] = cursor
        response = projection_client.get("/api/admin/ontology/projection-runs", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        seen.extend(item["id"] for item in body["items"])
        pages += 1
        # summary/groups/total are first-page-only.
        if pages == 1:
            assert body["summary"] is not None
            assert body["total"] == 5
        else:
            assert body["summary"] is None
            assert body["total"] is None
            assert body["groups"] == []
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert seen == expected_ids
    assert pages == 3


def test_projection_runs_rejects_garbage_cursor(projection_client: TestClient) -> None:
    response = projection_client.get(
        "/api/admin/ontology/projection-runs",
        params={"cursor": "not-a-cursor"},
    )

    assert response.status_code == 422


def test_stamped_counts_freeze_list_while_detail_recomputes(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The list serves stamped counts; mutations after stamping do not move the
    list row, while the detail endpoint recomputes live."""
    table, run = _seed_projection_run(db_session, project)
    stamp_projection_run_counts(db_session, run)
    db_session.commit()
    assert run.property_provenance_count == 1

    stamped_entity = db_session.scalars(
        select(Entity).where(col(Entity.projection_run_id) == run.id)
    ).one()
    db_session.add(
        OntologyPropertyProvenance(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=stamped_entity.id,
            property_name="region",
            value_fingerprint="def456",
            value_type="string",
            source_kind=AssetKind.DATATABLE.value,
            source_id=table.id,
            projection_run_id=run.id,
            projector_id=run.projector_id,
            write_scope=run.write_scope,
        )
    )
    db_session.commit()

    list_response = projection_client.get(
        "/api/admin/ontology/projection-runs",
        params={"project_id": str(project.id)},
    )
    assert list_response.status_code == 200, list_response.text
    [item] = list_response.json()["items"]
    assert item["counts"]["property_provenance"] == 1

    detail_response = projection_client.get(f"/api/admin/ontology/projection-runs/{run.id}")
    assert detail_response.status_code == 200, detail_response.text
    assert detail_response.json()["counts"]["property_provenance"] == 2


def test_projection_runs_status_and_source_filters(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table, _completed = _seed_projection_run(
        db_session,
        project,
        status="completed",
        started_at=datetime(2026, 5, 19, 10, 0, tzinfo=timezone.utc),
    )
    _seed_projection_run(
        db_session,
        project,
        status="failed",
        started_at=datetime(2026, 5, 19, 11, 0, tzinfo=timezone.utc),
    )

    response = projection_client.get(
        "/api/admin/ontology/projection-runs",
        params={
            "project_id": str(project.id),
            "status": "completed",
            "source_asset_kind": "datatable",
            "source_asset_id": str(table.id),
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["summary"]["completed"] == 1
    assert body["summary"]["failed"] == 0
    assert body["items"][0]["source"]["asset_id"] == str(table.id)


def test_projection_runs_reject_invalid_source_kind(projection_client: TestClient) -> None:
    response = projection_client.get(
        "/api/admin/ontology/projection-runs",
        params={"source_asset_kind": "spreadsheet"},
    )

    assert response.status_code == 422


def test_projection_run_group_assets_preserve_queued_execution_status(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Grouped projection source",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=2,
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Grouped ontology pipeline",
        status="active",
        active_version=1,
    )
    queued_execution = AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key="entities",
        partition_key=str(table.id),
        dedupe_key=f"{project.tenant_id}\x1fentities\x1f{table.id}\x1fqueued",
        status=AssetGraphExecutionStatus.QUEUED,
        source="pipeline_border",
    )
    running_execution = AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key="tabular_ontology",
        partition_key=str(table.id),
        dedupe_key=f"{project.tenant_id}\x1ftabular_ontology\x1f{table.id}\x1frunning",
        status=AssetGraphExecutionStatus.RUNNING,
        source="pipeline_border",
        last_started_at=datetime(2026, 5, 19, 12, 0, tzinfo=timezone.utc),
        last_finished_at=datetime(2026, 5, 19, 11, 0, tzinfo=timezone.utc),
    )
    db_session.add(table)
    db_session.add(definition)
    db_session.add(queued_execution)
    db_session.add(running_execution)
    db_session.flush()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            run_key=f"grouped-ontology-{uuid.uuid4()}",
            definition_version=1,
            trigger_reason="manual",
            status="running",
            started_at=datetime(2026, 5, 19, 11, 59, tzinfo=timezone.utc),
            output_assets=[
                {
                    "role": "pipeline_border_ontology_dispatch",
                    "source_asset_kind": "datatable",
                    "source_asset_id": str(table.id),
                    "target_asset_key": "entities",
                    "partition_key": str(table.id),
                    "asset_graph_execution_id": str(queued_execution.id),
                },
                {
                    "role": "pipeline_border_ontology_dispatch",
                    "source_asset_kind": "datatable",
                    "source_asset_id": str(table.id),
                    "target_asset_key": "tabular_ontology",
                    "partition_key": str(table.id),
                    "asset_graph_execution_id": str(running_execution.id),
                },
            ],
        )
    )
    db_session.commit()

    response = projection_client.get(
        "/api/admin/ontology/projection-runs",
        params={"project_id": str(project.id), "limit": "10"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    [group] = body["groups"]
    assert group["counts"]["queued"] == 1
    assert group["counts"]["running"] == 1
    assert group["completed_at"] is None
    statuses = {asset["target_asset_key"]: asset["status"] for asset in group["assets"]}
    assert statuses == {"entities": "queued", "tabular_ontology": "running"}
    completed = {asset["target_asset_key"]: asset["completed_at"] for asset in group["assets"]}
    assert completed == {"entities": None, "tabular_ontology": None}
