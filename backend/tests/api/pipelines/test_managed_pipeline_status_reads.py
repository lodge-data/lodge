"""Lifecycle reads omit saved content and retain pipeline access boundaries."""

import uuid

import pytest

from backend.models.pipelines import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import (
    create_pipeline_definition,
    create_pipeline_run_record,
    run_nodes_for_run,
)
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import _definition_payload
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import (
    pipeline_project_scope as pipeline_project_scope,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "pipeline_project_scope"),
]


def test_status_list_is_fast_metadata_and_full_reads_still_verify_snapshots(
    admin_client,
    db_session,
    project,
    connector,
    admin_user,
    monkeypatch,
):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _definition_payload(project, connector)
        ),
        actor_id=admin_user.id,
    )
    run = create_pipeline_run_record(
        db_session,
        definition=definition,
        run_key="status-only",
        trigger_reason="manual",
        actor_id=admin_user.id,
        input_fingerprints={"private": "private-snapshot-value"},
    )
    run.aggregate_counts = {"private": "private-snapshot-value"}
    run.terminal_error_summary = "private-snapshot-value"
    run.service_identity = "private-snapshot-value"
    db_session.add(run)
    node = run_nodes_for_run(db_session, run.id)[0]
    node.counts = {"private": "private-snapshot-value"}
    node.error_samples = [{"message": "private-snapshot-value"}]
    node.skipped_reason = "private-snapshot-value"
    node.input_fingerprints = {"private": "private-snapshot-value"}
    node.output_assets = [
        {"asset_kind": "file", "asset_id": str(uuid.uuid4()), "text": "private-snapshot-value"}
    ]
    db_session.add(node)
    db_session.commit()
    path = f"/api/admin/pipelines/runs?definition_id={definition.id}"
    with monkeypatch.context() as patch:

        def full_reader(*args, **kwargs):
            raise AssertionError("Status polling must not open historical snapshots")

        patch.setattr("backend.api.managed_pipelines.runs._run_read", full_reader)
        response = admin_client.get(path + "&include_details=false")
    assert response.status_code == 200, response.text
    result = response.json()[0]
    assert result["id"] == str(run.id)
    assert result["details_loaded"] is False
    assert result["status"] == "pending"
    assert result["nodes"][0]["node_key"] == "sync_market"
    assert result["nodes"][0]["status"] == "pending"
    assert "private-snapshot-value" not in response.text
    for full_path in [path, f"/api/admin/pipelines/runs/{run.id}?include_unavailable=true"]:
        full = admin_client.get(full_path)
        assert full.status_code == 200
        body = full.json()
        detail = body[0] if isinstance(body, list) else body
        assert detail["details_loaded"] is True
        assert detail["content_withheld"] is True
        assert "private-snapshot-value" not in full.text
    assert admin_client.get(f"/api/admin/pipelines/runs/{run.id}").status_code == 403
    assert (
        admin_client.get(
            path + "&include_details=false", headers={"X-Lodge-Branch-Id": str(uuid.uuid4())}
        ).status_code
        == 404
    )


@pytest.mark.parametrize("include_details", [True, False])
def test_status_read_cannot_swap_a_definition_into_another_project(
    admin_client,
    db_session,
    project,
    connector,
    admin_user,
    include_details,
):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            _definition_payload(project, connector)
        ),
        actor_id=admin_user.id,
    )
    other = Project(name="Other", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    response = admin_client.get(
        f"/api/admin/pipelines/runs?definition_id={definition.id}&project_id={other.id}&include_details={str(include_details).lower()}"
    )
    assert response.status_code == 404
