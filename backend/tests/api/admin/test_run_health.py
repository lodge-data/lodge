"""Project run health reads the ledgers without widening their audience."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_history_paginates_and_filters_across_ledgers(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        job_type="upload",
        status="complete",
        failed_files=1,
        created_at=now,
    )
    batch = OntologyExtractionBatch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="all",
        status="running",
        created_at=now,
    )
    old = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        job_type="upload",
        status="complete",
        created_at=now - timedelta(days=1),
    )
    db_session.add_all([job, batch, old])
    db_session.commit()
    url = f"/api/projects/{project.id}/activity/run-health/runs"
    first = admin_client.get(url, params={"limit": 1})
    assert first.status_code == 200, first.text
    seen = first.json()["items"]
    cursor = first.json()["next_cursor"]
    while cursor:
        page = admin_client.get(url, params={"limit": 1, "cursor": cursor})
        assert page.status_code == 200, page.text
        seen.extend(page.json()["items"])
        cursor = page.json()["next_cursor"]
    assert {str(job.id), str(batch.id), str(old.id)} <= {row["id"] for row in seen}
    assert len({(row["kind"], row["id"]) for row in seen}) == len(seen)
    attention = admin_client.get(url, params={"status": "attention"})
    assert attention.status_code == 200, attention.text
    assert str(job.id) in {row["id"] for row in attention.json()["items"]}
    assert str(old.id) not in {row["id"] for row in attention.json()["items"]}


def test_connection_success_is_not_last_attempt(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="fixture",
        last_sync_at=now,
    )
    db_session.add(connector)
    db_session.flush()
    good = now - timedelta(days=1)
    db_session.add_all(
        [
            IngestionJob(
                project_id=project.id,
                tenant_id=project.tenant_id,
                started_by=admin_user.id,
                connector_id=connector.id,
                job_type="connector_sync",
                status="complete",
                completed_at=good,
            ),
            IngestionJob(
                project_id=project.id,
                tenant_id=project.tenant_id,
                started_by=admin_user.id,
                connector_id=connector.id,
                job_type="connector_sync",
                status="complete",
                completed_at=now,
                failed_files=1,
            ),
        ]
    )
    db_session.commit()
    response = admin_client.get(f"/api/projects/{project.id}/activity/run-health/connections")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["items"] if row["id"] == str(connector.id))
    assert row["latest_sync_failed_items"] == 1
    assert datetime.fromisoformat(row["last_success_at"]).replace(tzinfo=timezone.utc) == good
    assert datetime.fromisoformat(row["last_sync_at"]).replace(tzinfo=timezone.utc) == now


def test_project_access(user_client: TestClient, project: Project) -> None:
    url = f"/api/projects/{project.id}/activity/run-health/runs"
    assert user_client.get(url).status_code == 404


def test_bad_parameters(admin_client: TestClient, project: Project) -> None:
    url = f"/api/projects/{project.id}/activity/run-health/runs"
    assert admin_client.get(url, params={"cursor": "invalid"}).status_code == 400
    assert admin_client.get(url, params={"status": "invalid"}).status_code == 400


def test_pipeline_latest_status_and_last_success(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    now = datetime.now(timezone.utc)
    definition = ManagedPipelineDefinition(
        project_id=project.id, tenant_id=project.tenant_id, name="Orders", triggers_enabled=False
    )
    db_session.add(definition)
    db_session.flush()
    for status, stamp in (("succeeded", now - timedelta(days=1)), ("failed", now)):
        db_session.add(
            ManagedPipelineRun(
                project_id=project.id,
                tenant_id=project.tenant_id,
                definition_id=definition.id,
                run_key=status,
                definition_version=1,
                trigger_reason="manual",
                status=status,
                created_at=stamp,
                completed_at=stamp,
            )
        )
    db_session.commit()
    response = admin_client.get(f"/api/projects/{project.id}/activity/run-health/pipelines")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["items"] if row["id"] == str(definition.id))
    assert row["latest_status"] == "failed"
    assert not row["triggers_enabled"]
    assert datetime.fromisoformat(row["last_success_at"]).replace(
        tzinfo=timezone.utc
    ) == now - timedelta(days=1)


def test_private_connection_is_not_visible_to_other_member(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    from backend.models.connectors.accounts import ConnectorAccount
    from backend.modules.permissions import add_member

    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="google_drive",
        display_name="Private",
        credentials_encrypted="fixture",
        audience="personal",
    )
    db_session.add(account)
    db_session.flush()
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        account_id=account.id,
        connector_type="google_drive",
        display_name="Private",
        credentials_encrypted="fixture",
    )
    db_session.add(connector)
    db_session.flush()
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status="failed",
    )
    db_session.add(job)
    db_session.commit()
    base = f"/api/projects/{project.id}/activity/run-health"
    connections = user_client.get(f"{base}/connections")
    assert connections.status_code == 200, connections.text
    assert str(connector.id) not in {row["id"] for row in connections.json()["items"]}
    runs = user_client.get(f"{base}/runs")
    assert runs.status_code == 200, runs.text
    assert str(job.id) not in {row["id"] for row in runs.json()["items"]}


def test_history_does_not_mix_branch_runs(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Working")
    db_session.add(branch)
    db_session.flush()
    main = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        job_type="upload",
    )
    working = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=branch.id,
        started_by=admin_user.id,
        job_type="upload",
    )
    db_session.add(main)
    db_session.commit()
    with selected_branch_scope(branch.id):
        db_session.add(working)
        db_session.commit()
    url = f"/api/projects/{project.id}/activity/run-health/runs"
    main_response = admin_client.get(url)
    branch_response = admin_client.get(url, headers={"X-Lodge-Branch-Id": str(branch.id)})
    assert main_response.status_code == 200, main_response.text
    assert branch_response.status_code == 200, branch_response.text
    main_ids = {row["id"] for row in main_response.json()["items"]}
    branch_ids = {row["id"] for row in branch_response.json()["items"]}
    assert str(main.id) in main_ids and str(working.id) not in main_ids
    assert str(working.id) in branch_ids and str(main.id) not in branch_ids
