"""Two projects under one admin owner, each seeded with automation resources.

The admin owns both projects and every tenant capability, so the only thing
standing between a key granted one project and the other project's rows is the
key's allowlist. That is the condition the automation contracts need.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import _definition_payload
from backend.tests.contracts.access.project_key_helpers import (
    ALL_PUBLIC_SCOPES,
    call,
    issue_key,
)

FUNCTION_SOURCE = "def run(context):\n    return {'outputs': []}\n"


@dataclass(frozen=True)
class AutomationWorld:
    granted: dict[str, uuid.UUID]
    other: dict[str, uuid.UUID]
    token: str


def _seed_project(
    client: TestClient, session: Session, seed_token: str, project: Project
) -> dict[str, uuid.UUID]:
    from backend.core.connectors.security.crypto import encrypt_credentials

    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake"}),
        status="active",
        config_json={},
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Leads",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "lead_id", "type": "TEXT"}],
    )
    session.add_all([connector, table])
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="lead mapping",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "lead"},
    )
    session.add(mapping)
    session.flush()
    materialization = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="succeeded",
    )
    session.add(materialization)
    session.commit()

    def seed(method: str, path: str, body: dict | None = None) -> dict:
        response = call(client, seed_token, (method, path, body))
        assert response.status_code < 400, response.text
        return response.json()

    function = seed(
        "POST",
        "/api/ontology/functions",
        {"project_id": str(project.id), "name": "score", "source_code": FUNCTION_SOURCE},
    )
    definition = seed(
        "POST", "/api/admin/pipelines/definitions", _definition_payload(project, connector)
    )
    run = seed(
        "POST",
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        {"trigger_key": "manual"},
    )
    task = seed(
        "POST",
        "/api/admin/pipelines/agent-tasks",
        {"project_id": str(project.id), "name": "triage", "goal_prompt": "Triage new leads."},
    )
    return {
        "project": project.id,
        "connector": connector.id,
        "table": table.id,
        "mapping": mapping.id,
        "materialization": materialization.id,
        "function": uuid.UUID(function["id"]),
        "definition": uuid.UUID(definition["id"]),
        "run": uuid.UUID(run["id"]),
        "task": uuid.UUID(task["id"]),
    }


@pytest.fixture
def automation_world(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> AutomationWorld:
    monkeypatch.setattr(
        "backend.api.managed_pipelines.runs.enqueue_managed_pipeline_advance",
        lambda **_kwargs: None,
    )
    other = Project(tenant_id=project.tenant_id, name="Other project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    seed_token = issue_key(db_session, admin_user, None, ALL_PUBLIC_SCOPES)
    return AutomationWorld(
        granted=_seed_project(client, db_session, seed_token, project),
        other=_seed_project(client, db_session, seed_token, other),
        token=issue_key(db_session, admin_user, [project.id], ALL_PUBLIC_SCOPES),
    )


# Controls are skipped where success needs real table data or dispatches work.
