"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_access import (
    SNAPSHOT,
    snapshot_digest,
    snapshot_reference,
)
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.support.database_roles import owner_role

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_actor_scope"),
]


def test_start_from_node_reuses_durable_upstream_outputs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scope_lineage_project(
        db_session,
        project=project,
        admin_user=admin_user,
        connector=connector,
    )
    transform = _create_transform(db_session, project, admin_user)
    output_id = _patch_transform_executor(monkeypatch, row_count=4)
    table_id = uuid.uuid4()
    persist_stored_table(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        table_id=table_id,
        display_name="Prior connector table",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        row_count=2,
    )
    table = db_session.get(DataTable, table_id)
    assert table is not None
    table.connector_config_id = connector.id
    db_session.add(table)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _connector_transform_payload(project, connector, transform)
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    prior = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:prior-durable-output",
        trigger_reason="manual",
        actor_id=admin_user.id,
    )
    prior_nodes = {node.node_key: node for node in run_nodes_for_run(db_session, prior.id)}
    for node in prior_nodes.values():
        # The original run proves what each step read; reusing a step keeps that proof.
        seal_node_inputs(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key=node.node_key,
                node_type=node.node_type,
                config={},
                dependencies=[],
                enabled=True,
            ),
            run_node=node,
            run_nodes=prior_nodes,
        )
        node.status = ManagedPipelineRunStatus.SUCCEEDED.value
        node.completed_at = datetime.now(timezone.utc)
        if node.node_key == "sync_market":
            node.output_assets = [
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": str(table.id),
                    "role": "connector_output",
                }
            ]
            node.counts = {"processed_files": 2}
        db_session.add(node)
    prior.status = ManagedPipelineRunStatus.SUCCEEDED.value
    prior.completed_at = datetime.now(timezone.utc)
    db_session.add(prior)
    db_session.commit()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition.id}/runs",
        json={
            "run_key": f"manual:start-from-transform:{uuid.uuid4()}",
            "start_node_keys": ["publish_market"],
        },
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["input_fingerprints"]["run_scope"] == "start_from_node"
    assert body["input_fingerprints"]["start_node_keys"] == ["publish_market"]
    _advance_run_for_assertions(
        db_session,
        project=project,
        run_id=body["id"],
        actor_id=admin_user.id,
    )
    detail = admin_client.get(f"/api/admin/pipelines/runs/{body['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    _assert_unmapped_tables_noted(body)
    nodes = {node["node_key"]: node for node in body["nodes"]}
    assert nodes["sync_market"]["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert nodes["sync_market"]["input_fingerprints"]["reused_from_run_id"] == str(prior.id)
    assert nodes["sync_market"]["counts"]["phase"] == "reused_output"
    assert nodes["sync_market"]["output_assets"][0]["asset_id"] == str(table.id)
    assert nodes["publish_market"]["status"] == ManagedPipelineRunStatus.SUCCEEDED.value
    assert any(asset["asset_id"] == str(output_id) for asset in body["output_assets"])
    run = db_session.get(ManagedPipelineRun, uuid.UUID(body["id"]))
    assert run is not None
    assert run.tenant_id == project.tenant_id
    assert {node.tenant_id for node in run_nodes_for_run(db_session, uuid.UUID(body["id"]))} == {
        project.tenant_id
    }


def test_repeated_start_from_node_reuses_the_original_producer(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    with owner_role(db_session):
        _scope_lineage_project(
            db_session, project=project, admin_user=admin_user, connector=connector
        )
        transform = _create_transform(db_session, project, admin_user)
        definition = create_pipeline_definition(
            db_session,
            project=project,
            body=ManagedPipelineDefinitionCreate.model_validate(
                _connector_transform_payload(project, connector, transform)
            ),
            actor_id=admin_user.id,
        )
        db_session.commit()
        prior = create_pipeline_run_record(
            db_session,
            definition=definition,
            run_key=f"manual:producer:{uuid.uuid4()}",
            trigger_reason="manual",
            actor_id=admin_user.id,
        )
        producer = next(
            node
            for node in run_nodes_for_run(db_session, prior.id)
            if node.node_key == "sync_market"
        )
        producer.status = ManagedPipelineRunStatus.SUCCEEDED.value
        producer.completed_at = datetime.now(timezone.utc)
        asset = {"rows": [{"value": 1}]}
        asset[SNAPSHOT] = {
            "receipt_id": str(uuid.uuid4()),
            "run_id": str(producer.run_id),
            "node_id": str(producer.id),
            "digest": snapshot_digest(asset),
        }
        producer.output_assets = [asset]
        db_session.add(producer)
        db_session.commit()

        # More than the candidate limit: retrying a partial run must not turn
        # copies of the same output into a chain of new producers.
        for _ in range(12):
            run = create_pipeline_run_record(
                db_session,
                definition=definition,
                run_key=f"manual:retry:{uuid.uuid4()}",
                trigger_reason="manual",
                actor_id=admin_user.id,
                start_node_keys=["publish_market"],
            )
            reused = next(
                node
                for node in run_nodes_for_run(db_session, run.id)
                if node.node_key == "sync_market"
            )
            assert reused.input_fingerprints["reused_from_run_node_id"] == str(producer.id)
            assert snapshot_reference(reused, reused.output_assets[0]) == {
                "snapshot": asset[SNAPSHOT]
            }
            db_session.commit()


def test_start_from_node_reuses_branch_outputs_only_on_that_branch(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    _scope_lineage_project(
        db_session,
        project=project,
        admin_user=admin_user,
        connector=connector,
    )
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _connector_transform_payload(project, connector, transform)
        ),
        actor_id=admin_user.id,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Start-from-node branch {uuid.uuid4()}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    branch_entity_id = str(uuid.uuid4())
    prior_output = [
        {
            "asset_kind": "primitive_asset_bundle",
            "role": "ontology_entities",
            "rows": [{"row_type": "draft", "entity_id": branch_entity_id}],
            "row_count": 1,
        }
    ]
    with project_branch_scope(branch.id):
        prior = create_pipeline_run_record(
            db_session,
            definition=definition,
            run_key="manual:prior-branch-output",
            trigger_reason="manual",
            actor_id=admin_user.id,
            project_branch_id=branch.id,
        )
        for node in run_nodes_for_run(db_session, prior.id):
            if node.node_key == "sync_market":
                node.status = ManagedPipelineRunStatus.SUCCEEDED.value
                node.output_assets = prior_output
            else:
                node.status = ManagedPipelineRunStatus.SKIPPED.value
            node.completed_at = datetime.now(timezone.utc)
            db_session.add(node)
        prior.status = ManagedPipelineRunStatus.SUCCEEDED.value
        prior.completed_at = datetime.now(timezone.utc)
        db_session.add(prior)
        db_session.commit()
        prior_id = prior.id

        run = create_pipeline_run_record(
            db_session,
            definition=definition,
            run_key="manual:start-from-branch-output",
            trigger_reason="manual",
            actor_id=admin_user.id,
            project_branch_id=branch.id,
            start_node_keys=["publish_market"],
        )
        db_session.commit()
        nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run.id)}

    # A branch reuses its own prior output by reference; the entity it names
    # already lives on this branch, so nothing is copied.
    reused = nodes["sync_market"]
    assert reused.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert reused.counts["phase"] == "reused_output"
    assert reused.input_fingerprints["reused_from_run_id"] == str(prior_id)
    assert reused.output_assets == prior_output

    main_run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:start-on-main-ignores-branch-output",
        trigger_reason="manual",
        actor_id=admin_user.id,
        start_node_keys=["publish_market"],
    )
    db_session.commit()

    main_nodes = {node.node_key: node for node in run_nodes_for_run(db_session, main_run.id)}
    assert main_nodes["sync_market"].status == ManagedPipelineRunStatus.SKIPPED.value
    assert main_nodes["sync_market"].skipped_reason == "outside partial run scope"


def test_start_from_node_does_not_run_missing_upstream_work(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _connector_transform_payload(project, connector, transform)
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()

    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="manual:start-without-durable-output",
        trigger_reason="manual",
        actor_id=admin_user.id,
        start_node_keys=["publish_market"],
    )

    assert run.input_fingerprints["run_scope"] == "start_from_node"
    nodes = {node.node_key: node for node in run_nodes_for_run(db_session, run.id)}
    assert nodes["sync_market"].status == ManagedPipelineRunStatus.SKIPPED.value
    assert nodes["sync_market"].skipped_reason == "outside partial run scope"
    assert nodes["publish_market"].status == ManagedPipelineRunStatus.PENDING.value


def test_manual_run_rejects_unknown_start_node(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
    db_session: Session,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    definition = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_connector_transform_payload(project, connector, transform),
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"trigger_key": "manual", "start_node_keys": ["missing_step"]},
    )

    assert response.status_code == 422
    assert "start_node_keys contains unknown nodes" in response.json()["detail"]
