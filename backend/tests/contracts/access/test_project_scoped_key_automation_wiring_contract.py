"""A project-scoped key's pipeline cannot name another project's rows, and the gate
that admits the key stays inside the reviewed public contract."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import _definition_payload
from backend.tests.contracts.access.automation_world import (
    AutomationWorld,
)
from backend.tests.contracts.access.project_key_helpers import call, issue_key

pytestmark = pytest.mark.integration


def _rule_on_table(session: Session, table_id: uuid.UUID, tenant_id: uuid.UUID) -> uuid.UUID:
    from backend.models.tables.data_quality_rules import DataQualityRule

    rule = DataQualityRule(
        tenant_id=tenant_id,
        asset_kind="datatable",
        asset_id=table_id,
        name=f"rule-{uuid.uuid4().hex[:8]}",
        rule_type="row_count_min",
        config={"min": 1},
    )
    session.add(rule)
    session.commit()
    return rule.id


# A definition lives in the granted project, but each node may name a row by id.
# The service must refuse a row from another project, or the key's pipeline
# would read or act on that project's data at run time.
_NODE_REFERENCES = [
    pytest.param(
        lambda r, rule: {
            "node_key": "sync_other",
            "node_type": "connector_sync",
            "display_name": "Sync",
            "config": {"connector_id": str(r["connector"])},
        },
        id="connector_sync.connector_id",
    ),
    pytest.param(
        lambda r, rule: {
            "node_key": "score",
            "node_type": "function_run",
            "display_name": "Score",
            "config": {"function_id": str(r["function"])},
            "dependencies": [{"node_key": "sync_market"}],
        },
        id="function_run.function_id",
    ),
    pytest.param(
        lambda r, rule: {
            "node_key": "check",
            "node_type": "quality_check",
            "display_name": "Check",
            "config": {"rule_id": str(rule)},
            "dependencies": [{"node_key": "sync_market"}],
        },
        id="quality_check.rule_id",
    ),
]


@pytest.mark.parametrize("node", _NODE_REFERENCES)
def test_project_scoped_key_cannot_wire_another_projects_rows_into_its_pipeline(
    client: TestClient,
    db_session: Session,
    project: Project,
    automation_world: AutomationWorld,
    node,
) -> None:
    world = automation_world
    granted_connector = db_session.get(ConnectorConfig, world.granted["connector"])

    def payload(refs: dict[str, uuid.UUID]) -> dict:
        rule = _rule_on_table(db_session, refs["table"], project.tenant_id)
        body = _definition_payload(project, granted_connector)
        body["name"] = f"wired-{uuid.uuid4().hex[:8]}"
        body["nodes"].append(node(refs, rule))
        return body

    path = "/api/admin/pipelines/definitions"
    denied = call(client, world.token, ("POST", path, payload(world.other)))
    assert denied.status_code == 422, denied.text[:300]
    assert "different project" in denied.text, denied.text
    allowed = call(client, world.token, ("POST", path, payload(world.granted)))
    assert allowed.status_code == 201, allowed.text[:300]


def _request(method: str, path: str):
    from starlette.requests import Request

    return Request(
        {"type": "http", "method": method, "path": path, "headers": [], "query_string": b""}
    )


def test_confined_gate_admits_a_project_key_only_on_published_operations() -> None:
    """Only manifest operations enforce scopes, so the gate refuses the key elsewhere."""
    from fastapi import HTTPException

    from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
    from backend.core.auth.base import AuthUser

    gate = require_project_confined_tenant_capability("tenant.pipeline.manage")
    key = AuthUser(
        user_id=str(uuid.uuid4()),
        email="key@test.local",
        display_name="key",
        granted_scopes=[],
        granted_project_ids=[uuid.uuid4()],
        key_owner_is_admin=True,
    )
    run = uuid.uuid4()

    assert gate(_request("GET", f"/api/admin/pipelines/runs/{run}"), key) is key
    with pytest.raises(HTTPException) as refused:
        gate(_request("GET", f"/api/admin/pipelines/runs/{run}/downstream-freshness"), key)
    assert refused.value.status_code == 403


def test_key_owner_admin_flag_is_not_serialized() -> None:
    from backend.core.auth.base import AuthUser

    user = AuthUser(
        user_id="u",
        email="key@test.local",
        display_name="key",
        granted_project_ids=[uuid.uuid4()],
        key_owner_is_admin=True,
    )
    assert "key_owner_is_admin" not in user.model_dump()


def test_pipeline_writes_need_write_pipelines(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    automation_world: AutomationWorld,
) -> None:
    project_id = automation_world.granted["project"]
    reader = issue_key(db_session, admin_user, [project_id], ["read:pipelines"])

    listed = call(client, reader, ("GET", f"/api/ontology/functions?project_id={project_id}", None))
    assert listed.status_code == 200, listed.text[:300]
    run = automation_world.granted["run"]
    refused = call(client, reader, ("POST", f"/api/admin/pipelines/runs/{run}/cancel", None))
    assert refused.status_code == 403
    assert "write:pipelines" in refused.text
