"""The tasks control flags work whose latest run failed, and only in its own project."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration

NOW = datetime.now(timezone.utc)


def _attention(client: TestClient, project: Project) -> dict[str, Any]:
    response = client.get(f"/api/projects/{project.id}/activity/run-health/attention")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _connector(db_session: Session, project: Project, **values: Any) -> ConnectorConfig:
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        credentials_encrypted="fixture",
        **{"connector_type": "google_drive", "display_name": "Drive", **values},
    )
    db_session.add(connector)
    db_session.flush()
    return connector


def _sync(
    project: Project,
    user: User,
    connector: ConnectorConfig,
    status: str,
    at: datetime,
    **values: Any,
) -> IngestionJob:
    return IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=user.id,
        connector_id=connector.id,
        job_type="connector_sync",
        status=status,
        created_at=at,
        **values,
    )


def test_failed_sync_shows_until_a_later_sync_succeeds(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _connector(db_session, project)
    failed = _sync(
        project,
        admin_user,
        connector,
        "failed",
        NOW - timedelta(hours=1),
        error_message="Token expired",
    )
    db_session.add(failed)
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert item["kind"] == "connection"
    assert item["source_id"] == str(connector.id)
    assert item["run_id"] == str(failed.id)
    assert item["status"] == "failed"
    assert item["reason"] == "Token expired"

    db_session.add(_sync(project, admin_user, connector, "complete", NOW))
    db_session.commit()
    assert _attention(admin_client, project)["items"] == []


def test_partial_sync_failure_needs_attention(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _connector(db_session, project)
    db_session.add(_sync(project, admin_user, connector, "complete", NOW, failed_files=3))
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert item["failed_items"] == 3
    assert item["finished_with_failures"] is True
    assert item["needs_reconnect"] is False


def test_sync_that_skipped_missing_items_needs_attention_by_name(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    skipped = [
        {"kind": "Slack channel", "item": "C2", "reason": "Invite the app back."},
        {"kind": "Slack channel", "item": "C3", "reason": "Invite the app back."},
    ]
    connector = _connector(
        db_session, project, display_name="Slack", last_sync_summary={"skipped_items": skipped}
    )
    sync = _sync(project, admin_user, connector, "complete", NOW)
    db_session.add(sync)
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert item["kind"] == "connection" and item["label"] == "Slack"
    assert item["run_id"] == str(sync.id)
    assert item["finished_with_failures"] is True
    assert item["failed_items"] == 2
    assert item["reason"] == (
        "The last sync skipped Slack channel C2, Slack channel C3. Invite the app back."
    )

    connector.last_sync_summary = {"tables": []}
    db_session.add(connector)
    db_session.commit()
    assert _attention(admin_client, project)["items"] == []


def test_run_health_names_ten_skipped_items_and_counts_the_rest(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    skipped = [{"kind": "Gmail label", "item": f"L{n}", "reason": "Gone."} for n in range(12)]
    connector = _connector(db_session, project, last_sync_summary={"skipped_items": skipped})
    db_session.add(_sync(project, admin_user, connector, "complete", NOW))
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert item["failed_items"] == 12
    assert "Gmail label L9, and 2 more listed on the connection page. Gone." in item["reason"]
    assert "L10" not in item["reason"]


def test_a_failing_connection_reports_its_failure_not_old_skips(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _connector(
        db_session,
        project,
        last_sync_summary={
            "skipped_items": [{"kind": "Asana project", "item": "1", "reason": "Gone."}]
        },
    )
    db_session.add(
        _sync(project, admin_user, connector, "failed", NOW, error_message="Token expired")
    )
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert item["status"] == "failed" and item["reason"] == "Token expired"


def test_blocked_connection_shows_without_any_sync(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    connector = _connector(
        db_session,
        project,
        status="error",
        last_error_kind="auth_revoked",
        last_error_at=NOW,
        consecutive_failures=1,
    )
    disconnected = _connector(db_session, project, status="disconnected")
    db_session.add(_connector(db_session, project))
    db_session.commit()

    items = _attention(admin_client, project)["items"]
    by_id = {row["source_id"]: row for row in items}
    assert set(by_id) == {str(connector.id), str(disconnected.id)}
    assert by_id[str(connector.id)]["status"] == "error"
    assert by_id[str(connector.id)]["error_kind"] == "auth_revoked"
    assert by_id[str(disconnected.id)]["status"] == "disconnected"
    assert all(row["needs_reconnect"] for row in items)


SLACK_REFUSAL = (
    "Lodge could not read any of the selected Slack channels (C1, C2). Slack cannot find "
    "this channel, or the app cannot see it."
)
STORED_SLACK_FAILURE = f"Connector sync failed: permission_drift -- {SLACK_REFUSAL}"


def test_a_pipeline_stopped_by_its_connection_points_at_it_in_plain_words(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    slack = _connector(
        db_session,
        project,
        connector_type="slack",
        display_name="Slack",
        status="error",
        last_error_kind="permission_drift",
        last_error_at=NOW,
        consecutive_failures=1,
    )
    db_session.add(
        _sync(project, admin_user, slack, "failed", NOW, error_message=STORED_SLACK_FAILURE)
    )
    definition = ManagedPipelineDefinition(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Slack private sync",
        created_by=admin_user.id,
        updated_by=admin_user.id,
        owner_id=admin_user.id,
    )
    db_session.add(definition)
    db_session.flush()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        step = ManagedPipelineNode(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            node_key="sync_slack",
            node_type="connector_sync",
            display_name="Sync Slack",
            config={"connector_id": str(slack.id)},
        )
        run = ManagedPipelineRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            run_key="blocked",
            definition_version=1,
            trigger_reason="manual",
            status="blocked",
            created_at=NOW,
            terminal_error_summary=STORED_SLACK_FAILURE,
        )
        db_session.add_all([step, run])
        db_session.flush()
        db_session.add(
            ManagedPipelineRunNode(
                tenant_id=project.tenant_id,
                project_id=project.id,
                run_id=run.id,
                definition_id=definition.id,
                node_id=step.id,
                node_key=step.node_key,
                node_type=step.node_type,
                status="failed",
            )
        )
        db_session.commit()

    by_kind = {row["kind"]: row for row in _attention(admin_client, project)["items"]}

    connection = by_kind["connection"]
    assert connection["reason"] == SLACK_REFUSAL
    assert connection["detail"] is None
    assert connection["needs_reconnect"] is False
    pipeline = by_kind["pipeline"]
    assert pipeline["reason"] == (
        "Stopped at its Slack connection step, which failed. The Slack connection entry "
        "says what to fix."
    )
    assert pipeline["detail"] == SLACK_REFUSAL


def test_a_pipeline_with_the_same_error_but_no_failed_connection_step_keeps_its_reason(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    slack = _connector(
        db_session, project, connector_type="slack", display_name="Slack", status="error"
    )
    db_session.add(
        _sync(project, admin_user, slack, "failed", NOW, error_message=STORED_SLACK_FAILURE)
    )
    definition = ManagedPipelineDefinition(
        project_id=project.id, tenant_id=project.tenant_id, name="Other"
    )
    db_session.add(definition)
    db_session.flush()
    db_session.add(
        ManagedPipelineRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            run_key="failed",
            definition_version=1,
            trigger_reason="manual",
            status="failed",
            created_at=NOW,
            terminal_error_summary=STORED_SLACK_FAILURE,
        )
    )
    db_session.commit()

    by_kind = {row["kind"]: row for row in _attention(admin_client, project)["items"]}

    assert by_kind["pipeline"]["reason"] == SLACK_REFUSAL


def test_pipeline_failure_clears_when_the_next_run_succeeds(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    definition = ManagedPipelineDefinition(
        project_id=project.id, tenant_id=project.tenant_id, name="Orders"
    )
    db_session.add(definition)
    db_session.flush()

    def run(status: str, at: datetime) -> ManagedPipelineRun:
        return ManagedPipelineRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            run_key=f"{status}-{at.timestamp()}",
            definition_version=1,
            trigger_reason="manual",
            status=status,
            created_at=at,
            terminal_error_summary="Step Load failed" if status == "failed" else None,
        )

    failed = run("failed", NOW - timedelta(hours=1))
    db_session.add(failed)
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert (item["kind"], item["label"], item["run_id"]) == ("pipeline", "Orders", str(failed.id))
    assert item["reason"] == "Step Load failed"

    db_session.add(run("succeeded", NOW))
    db_session.commit()
    assert _attention(admin_client, project)["items"] == []


def test_mapping_failure_clears_when_the_next_materialization_completes(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Assets",
        pg_table_name=f"data_{project.id.hex[:8]}_attention_assets",
        row_count=1,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Assets to Equipment",
        schema_fingerprint="schema",
        mapping_config={"entity_type": "equipment"},
    )
    db_session.add(mapping)
    db_session.flush()

    def run(status: str, at: datetime, **values: Any) -> TabularOntologyMaterializationRun:
        return TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="schema",
            status=status,
            created_at=at,
            **values,
        )

    db_session.add(run("failed", NOW - timedelta(hours=1), error="Column serial is missing"))
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert (item["kind"], item["label"]) == ("mapping", "Assets to Equipment")
    assert item["source_id"] == str(mapping.id)
    assert item["reason"] == "Column serial is missing"

    db_session.add(run("completed", NOW))
    db_session.commit()
    assert _attention(admin_client, project)["items"] == []


def test_failures_in_other_projects_and_tenants_are_invisible(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    tenant = Tenant(id=uuid.uuid4(), name="Other", slug=f"other-{uuid.uuid4().hex[:8]}")
    db_session.add(tenant)
    db_session.flush()
    sibling = Project(tenant_id=project.tenant_id, name="Sibling", owner_id=admin_user.id)
    foreign = Project(tenant_id=tenant.id, name="Foreign", owner_id=admin_user.id)
    db_session.add_all([sibling, foreign])
    db_session.flush()
    for other in (sibling, foreign):
        connector = _connector(db_session, other, status="error")
        db_session.add(_sync(other, admin_user, connector, "failed", NOW))
    # A row that names this project under another tenant is not this project's.
    own = _connector(db_session, project)
    stray = _sync(project, admin_user, own, "failed", NOW)
    stray.tenant_id = tenant.id
    db_session.add(stray)
    db_session.commit()

    assert _attention(admin_client, project)["items"] == []


def test_attention_requires_project_access(user_client: TestClient, project: Project) -> None:
    response = user_client.get(f"/api/projects/{project.id}/activity/run-health/attention")
    assert response.status_code == 404


def test_branch_failures_stay_on_their_branch(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Working")
    db_session.add(branch)
    db_session.flush()
    connector = _connector(db_session, project)
    db_session.commit()
    with selected_branch_scope(branch.id):
        job = _sync(project, admin_user, connector, "failed", NOW, project_branch_id=branch.id)
        db_session.add(job)
        db_session.commit()
        job_id = str(job.id)

    assert _attention(admin_client, project)["items"] == []
    response = admin_client.get(
        f"/api/projects/{project.id}/activity/run-health/attention",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert response.status_code == 200, response.text
    assert [row["run_id"] for row in response.json()["items"]] == [job_id]


def test_every_run_history_kind_is_judged_or_deliberately_left_out() -> None:
    from backend.modules.activity.attention import RUN_KIND_SOURCES
    from backend.modules.activity.run_health import RUN_KINDS

    assert set(RUN_KIND_SOURCES) == set(RUN_KINDS)


def test_ontology_and_legacy_runs_report_only_their_latest_failure(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.models.knowledge.identity_resolution_resolution import EntityResolutionContract
    from backend.models.knowledge.ontology_extraction_batches import OntologyExtractionBatch
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun
    from backend.models.pipelines.pipeline_runs import PipelineRun

    scope: dict[str, Any] = {"tenant_id": project.tenant_id, "project_id": project.id}
    contract = EntityResolutionContract(**scope, entity_type_name="vendor", version=1)
    db_session.add(contract)
    db_session.flush()
    earlier, later = NOW - timedelta(hours=1), NOW
    source = uuid.uuid4()

    def resolution(status: str, at: datetime, error: str | None = None) -> EntityResolutionRun:
        return EntityResolutionRun(
            **scope,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name="vendor",
            status=status,
            error_text=error,
            created_at=at,
        )

    def projection(status: str, at: datetime) -> OntologyProjectionRun:
        return OntologyProjectionRun(
            **scope,
            status=status,
            source_asset_kind="note",
            source_asset_id=source,
            projector_id="test",
            write_scope="test",
            created_at=at,
        )

    db_session.add_all(
        [
            OntologyExtractionBatch(
                **scope, scope_kind="all", status="failed", created_at=later, last_error="Limited"
            ),
            OntologyExtractionBatch(
                **scope, scope_kind="all", status="completed", created_at=earlier
            ),
            resolution("failed", later, "Out of memory"),
            resolution("completed", earlier),
            projection("completed", later),
            projection("failed", earlier),
            PipelineRun(
                **scope,
                pipeline_type="web_corpus_sync",
                status="completed",
                failed_items=2,
                created_at=later,
            ),
        ]
    )
    db_session.commit()

    items = {row["kind"]: row for row in _attention(admin_client, project)["items"]}
    assert set(items) == {"extraction", "resolution", "legacy_pipeline"}
    assert items["extraction"]["reason"] == "Limited"
    assert items["resolution"]["label"] == "vendor"
    assert items["resolution"]["reason"] == "Out of memory"
    assert items["resolution"]["source_id"] == str(contract.id)
    assert items["legacy_pipeline"]["finished_with_failures"] is True


def test_a_source_nobody_set_up_is_not_a_failure(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun
    from backend.modules.ontology.asset_contracts.tabular import UNMAPPED_TABLE_REASON

    def table(name: str) -> DataTable:
        row = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name=name,
            pg_table_name=f"data_{project.id.hex[:8]}_{name.lower()}",
            row_count=1,
        )
        db_session.add(row)
        db_session.flush()
        return row

    unmapped, broken = table("Unmapped"), table("Broken")

    def blocked(source: DataTable, blockers: list[str]) -> OntologyProjectionRun:
        return OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            status="blocked",
            failure_summary="Ontology contract incomplete",
            source_asset_kind="datatable",
            source_asset_id=source.id,
            projector_id="test",
            write_scope="test",
            metadata_json={"contract_blockers": blockers},
            created_at=NOW,
        )

    db_session.add_all(
        [
            blocked(unmapped, [UNMAPPED_TABLE_REASON]),
            blocked(broken, [UNMAPPED_TABLE_REASON, "Column 'Due date' has no type."]),
        ]
    )
    db_session.commit()

    [item] = _attention(admin_client, project)["items"]
    assert item["kind"] == "projection"
    assert item["source_key"].endswith(str(broken.id))


def _resolution_rows(client: TestClient, project: Project) -> list[dict[str, Any]]:
    return [row for row in _attention(client, project)["items"] if row["kind"] == "resolution"]


def test_resolution_reports_one_entry_per_entity_type_across_contract_versions(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.models.knowledge.identity_resolution_resolution import EntityResolutionContract

    scope: dict[str, Any] = {"tenant_id": project.tenant_id, "project_id": project.id}
    versions = [
        EntityResolutionContract(
            **scope, entity_type_name="team", version=version, enabled=version == 3
        )
        for version in (1, 2, 3)
    ]
    venue = EntityResolutionContract(**scope, entity_type_name="venue", version=1)
    db_session.add_all([*versions, venue])
    db_session.flush()

    def run(
        contract: EntityResolutionContract, status: str, at: datetime, error: str | None = None
    ) -> EntityResolutionRun:
        return EntityResolutionRun(
            **scope,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status=status,
            error_text=error,
            created_at=at,
        )

    db_session.add_all(
        [
            run(versions[0], "failed", NOW - timedelta(hours=3), "first"),
            run(versions[1], "failed", NOW - timedelta(hours=2), "second"),
            run(versions[2], "failed", NOW - timedelta(hours=1), "third"),
            run(venue, "failed", NOW - timedelta(hours=4), "venue"),
        ]
    )
    db_session.commit()

    by_label = {row["label"]: row for row in _resolution_rows(admin_client, project)}
    assert set(by_label) == {"team", "venue"}
    assert by_label["team"]["reason"] == "third"
    assert by_label["team"]["source_id"] == str(versions[2].id)

    db_session.add(run(versions[2], "completed", NOW))
    db_session.commit()

    assert [row["label"] for row in _resolution_rows(admin_client, project)] == ["venue"]
