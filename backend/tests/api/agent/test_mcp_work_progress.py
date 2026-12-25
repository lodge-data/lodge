"""Live MCP progress keeps the original route's scope and project checks."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.mcp.work_progress import RESOURCE_URI, TOOL_NAME, _summary
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,  # noqa: F401 - fixture export
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _datatable,
    _mapping,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


def _rpc(client, key, method, params):
    return client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {key}"},
    )


def _job(session, project, user):
    job = IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=user.id,
        job_type="connector_sync",
        status="pending",
        result_details={"phase_label": "Waiting for capacity", "full_detail": "complete evidence"},
    )
    session.add(job)
    session.commit()
    return job


def _arguments(project, job):
    return {
        "project_id": str(project.id),
        "items": [{"kind": "import", "id": str(job.id), "label": "Team statistics"}],
    }


def _watch(client, key, arguments):
    return _rpc(client, key, "tools/call", {"name": TOOL_NAME, "arguments": arguments}).json()[
        "result"
    ]


def test_progress_view_reads_real_job_and_keeps_full_model_result(
    client: TestClient, db_session: Session
):
    user = make_user(db_session)
    project = make_project(db_session, user)
    job = _job(db_session, project, user)
    key = issue_key(db_session, user, ["read:documents"], [project.id])
    tools = _rpc(client, key, "tools/list", {}).json()["result"]["tools"]
    tool = next(item for item in tools if item["name"] == TOOL_NAME)
    assert tool["_meta"]["ui"]["resourceUri"] == RESOURCE_URI
    resource = _rpc(client, key, "resources/read", {"uri": RESOURCE_URI}).json()["result"]
    assert resource["contents"][0]["mimeType"] == "text/html;profile=mcp-app"
    result = _watch(client, key, _arguments(project, job))
    assert result["structuredContent"]["items"][0]["message"] == "Waiting for available capacity"
    assert (
        json.loads(result["content"][0]["text"])["results"][0]["result_details"]["full_detail"]
        == "complete evidence"
    )
    job.status = "complete"
    job.failed_files = 2
    db_session.add(job)
    db_session.commit()
    item = _watch(client, key, _arguments(project, job))["structuredContent"]["items"][0]
    assert item["state"] == "attention"
    assert item["message"] == "Finished with some files needing review"


def test_progress_does_not_bypass_the_granted_read_scope(client: TestClient, db_session: Session):
    user = make_user(db_session)
    project = make_project(db_session, user)
    job = _job(db_session, project, user)
    key = issue_key(db_session, user, ["read:projects"], [project.id])
    result = _watch(client, key, _arguments(project, job))
    assert result["structuredContent"]["items"][0]["state"] == "unknown"
    assert "complete evidence" not in result["content"][0]["text"]


def test_progress_reads_real_pipeline_mapping_and_resolution_runs(
    client: TestClient, db_session: Session
):
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        definition = ManagedPipelineDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="Data pipeline"
        )
        contract = EntityResolutionContract(
            project_id=project.id, tenant_id=project.tenant_id, entity_type_name="team"
        )
        db_session.add_all([definition, contract])
        db_session.flush()
        pipeline = ManagedPipelineRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            definition_version=1,
            run_key=str(uuid.uuid4()),
            trigger_reason="manual",
            status="running",
        )
        resolution = EntityResolutionRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            contract_id=contract.id,
            contract_version=1,
            entity_type_name="team",
            status="queued",
        )
        table = _datatable(db_session, project, name="Teams", columns=[], row_count=10)
        mapping = _mapping(
            db_session, table, entity_type="team", identity_columns=["id"], name_column=None
        )
        materialization = TabularOntologyMaterializationRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="running",
            rows_processed=3,
            rows_total=10,
        )
        db_session.add_all([pipeline, resolution, materialization])
        db_session.commit()
        items = [
            {"kind": "pipeline", "id": str(pipeline.id), "label": "Pipeline"},
            {"kind": "mapping", "id": str(materialization.id), "label": "Mapping"},
            {"kind": "resolution", "id": str(resolution.id), "label": "Resolution"},
        ]
    key = issue_key(
        db_session, user, ["read:pipelines", "read:entities", "read:resolution"], [project.id]
    )
    # The in-process API fixture shares one session across calls. Read the real
    # routes individually here; production gives parallel calls separate sessions.
    summaries = [
        _watch(client, key, {"project_id": str(project.id), "items": [item]})["structuredContent"][
            "items"
        ][0]
        for item in items
    ]
    assert [item["state"] for item in summaries] == ["working", "working", "waiting"]
    assert summaries[1]["counts"] == {"done": 3, "total": 10}


def test_progress_cannot_mix_work_from_another_project(client: TestClient, db_session: Session):
    user = make_user(db_session)
    project = make_project(db_session, user)
    other = make_project(db_session, user)
    job = _job(db_session, other, user)
    key = issue_key(db_session, user, ["read:documents"])
    result = _watch(client, key, _arguments(project, job))
    assert result["structuredContent"]["items"][0]["state"] == "unknown"
    assert "complete evidence" not in result["content"][0]["text"]


def test_progress_rejects_duplicates_and_invalid_branch(client: TestClient, db_session: Session):
    user = make_user(db_session)
    project = make_project(db_session, user)
    job = _job(db_session, project, user)
    key = issue_key(db_session, user, ["read:documents"], [project.id])
    arguments = _arguments(project, job)
    arguments["items"].append(dict(arguments["items"][0]))
    assert _watch(client, key, arguments)["isError"] is True
    arguments["items"].pop()
    arguments["items"][0]["branch_id"] = str(uuid.uuid4()) + "\nheader"
    assert _watch(client, key, arguments)["isError"] is True


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
def test_terminal_status_takes_precedence_over_stale_capacity_detail(status):
    summary = _summary(
        {"kind": "import", "id": str(uuid.uuid4()), "label": "Data"},
        {"status": status, "result_details": {"phase_label": "Waiting for capacity"}},
    )
    assert summary["state"] == ("done" if status == "completed" else "attention")


def test_stalled_health_is_visible_even_before_the_status_changes():
    summary = _summary(
        {"kind": "mapping", "id": str(uuid.uuid4()), "label": "Teams"},
        {"status": "running", "health": {"stalled": True}, "rows_processed": 5, "rows_total": 20},
    )
    assert summary["message"] == "Taking longer than expected"
    assert summary["counts"] == {"done": 5, "total": 20}


def test_usage_limit_is_not_reported_as_an_ordinary_queue():
    summary = _summary(
        {"kind": "import", "id": str(uuid.uuid4()), "label": "Data"},
        {"status": "pending", "result_details": {"phase_label": "Waiting for usage"}},
    )
    assert summary["state"] == "attention"
    assert summary["message"] == "Usage limit needs attention"


@pytest.mark.parametrize(
    ("kind", "details", "message"),
    [
        ("import", {"failed_files": 2}, "Finished with some files needing review"),
        ("mapping", {"failed_row_count": 2}, "Some records need attention"),
        ("mapping", {"unresolved_target_count": 2}, "Some links need attention"),
    ],
)
def test_partial_results_are_not_reported_as_clean_completion(kind, details, message):
    summary = _summary(
        {"kind": kind, "id": str(uuid.uuid4()), "label": "Data"},
        {"status": "completed", **details},
    )
    assert summary["state"] == "attention"
    assert summary["message"] == message
