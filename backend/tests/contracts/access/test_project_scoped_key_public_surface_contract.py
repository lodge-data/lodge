"""A project-scoped key reaches each published family only inside its project.

The key's owner here administers the tenant and owns BOTH projects, so every
denial below comes from the key's allowlist and nothing else. Each denied case has
a control on the granted project, which is what proves the route works for the key
at all: a route that 404'd for every key would pass the denial half alone.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.tests.contracts.access.project_key_helpers import (
    ALL_PUBLIC_SCOPES,
    RequestBuilder,
    assert_confined,
    call,
    issue_key,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class _World:
    granted: dict[str, uuid.UUID]
    other: dict[str, uuid.UUID]
    token: str


def _seed_project(session: Session, project: Project, owner: User) -> dict[str, uuid.UUID]:
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.modules.ontology.operations import create_operation_type

    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake"}),
        status="active",
        config_json={},
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="source",
        source_path="source.txt",
        mime_type="text/plain",
        content_hash=uuid.uuid4().hex,
        chunk_count=0,
        processing_status="complete",
        kind="text",
    )
    session.add_all([connector, document])
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="lead",
            display_name="Lead",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [{"name": "new", "display_name": "New"}],
            },
        )
    )
    operation_type = create_operation_type(
        session,
        project=project,
        name="triage",
        display_name="Triage",
        target_entity_type="lead",
        execution_adapter="noop",
        actor_id=owner.id,
    )
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="triage new leads",
        entity_type="lead",
        trigger_kind="state_entered",
        trigger_config={"state": "new"},
        operation_type_id=operation_type.id,
        enabled=False,
        created_by=owner.id,
    )
    session.add(rule)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="agent work")
    session.add(branch)
    session.flush()
    change = ProjectBranchChange(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        resource_kind="entity",
        resource_id=(resource_id := uuid.uuid4()),
        logical_resource_id=resource_id,
        display_name="lead",
        change_type="created",
        after_fingerprint="fingerprint",
    )
    session.add(change)
    session.commit()
    return {
        "project": project.id,
        "connector": connector.id,
        "document": document.id,
        "operation_type": operation_type.id,
        "rule": rule.id,
        "branch": branch.id,
        "change": change.id,
    }


@pytest.fixture
def world(db_session: Session, admin_user: User, project: Project) -> _World:
    other = Project(
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)
    return _World(
        granted=_seed_project(db_session, project, admin_user),
        other=_seed_project(db_session, other, admin_user),
        token=issue_key(db_session, admin_user, [project.id], ALL_PUBLIC_SCOPES),
    )


# Controls are skipped only where success would dispatch external work.
_CASES = [
    pytest.param(
        lambda r: ("GET", f"/api/connectors?project_id={r['project']}", None),
        True,
        id="connectors.list",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/connectors/{r['connector']}", None), True, id="connectors.get"
    ),
    pytest.param(
        lambda r: ("GET", f"/api/connectors/{r['connector']}/sync-runs", None),
        True,
        id="connectors.sync_runs",
    ),
    pytest.param(
        lambda r: (
            "POST",
            "/api/connectors",
            {
                "project_id": str(r["project"]),
                "connector_type": "coingecko",
                "display_name": "Prices",
                "credentials": {},
                "config": {},
            },
        ),
        False,
        id="connectors.create",
    ),
    pytest.param(
        lambda r: ("PATCH", f"/api/connectors/{r['connector']}", {"display_name": "Renamed"}),
        True,
        id="connectors.patch",
    ),
    pytest.param(
        lambda r: ("POST", f"/api/connectors/{r['connector']}/credentials", {"credentials": {}}),
        False,
        id="connectors.credentials",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/documents?project_id={r['project']}", None),
        True,
        id="documents.list",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/documents/{r['document']}", None), True, id="documents.get"
    ),
    pytest.param(
        lambda r: ("GET", f"/api/documents/{r['document']}/chunks", None),
        True,
        id="documents.chunks",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/documents/{r['document']}/elements", None),
        True,
        id="documents.elements",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/documents/{r['document']}/original", None),
        False,
        id="documents.original",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/operational-rules?project_id={r['project']}", None),
        True,
        id="rules.list",
    ),
    pytest.param(
        lambda r: (
            "POST",
            "/api/ontology/operational-rules",
            {
                "project_id": str(r["project"]),
                "name": "second rule",
                "entity_type": "lead",
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "new"},
                "operation_type_id": str(r["operation_type"]),
            },
        ),
        True,
        id="rules.create",
    ),
    pytest.param(
        lambda r: (
            "PUT",
            f"/api/ontology/operational-rules/{r['rule']}",
            {
                "name": "renamed rule",
                "entity_type": "lead",
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "new"},
                "operation_type_id": str(r["operation_type"]),
            },
        ),
        True,
        id="rules.update",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/ontology/operational-rules/{r['rule']}/enabled",
            {"enabled": False},
        ),
        True,
        id="rules.enabled",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/operational-rules/{r['rule']}/firings", None),
        True,
        id="rules.firings",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/admin/pipelines/branches/{r['branch']}/changes/stage",
            {"staged": True, "change_ids": [str(r["change"])]},
        ),
        True,
        id="branches.stage_changes",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/admin/pipelines/branches/{r['branch']}/changes/stage",
            {"staged": True, "all_matching": True},
        ),
        True,
        id="branches.stage_all_matching",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/projects/{r['project']}/setup", None),
        True,
        id="setup.get",
    ),
    pytest.param(
        lambda r: ("PUT", f"/api/projects/{r['project']}/setup/goal", {"goal": "Weekly report"}),
        True,
        id="setup.goal",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/projects/{r['project']}/input-requests", None),
        True,
        id="input_requests.list",
    ),
    pytest.param(
        lambda r: (
            "POST",
            f"/api/projects/{r['project']}/input-requests",
            {"kind": "free_text", "title": "What counts as an order?"},
        ),
        True,
        id="input_requests.create",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/tables?project_id={r['project']}", None),
        True,
        id="tables.list",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/entities/page?project_id={r['project']}", None),
        True,
        id="entities.query",
    ),
    pytest.param(
        lambda r: ("GET", f"/api/ontology/entities/facets?project_id={r['project']}", None),
        True,
        id="entities.facets",
    ),
]


@pytest.mark.parametrize(("build", "control"), _CASES)
def test_project_scoped_key_is_denied_outside_its_project(
    client: TestClient, world: _World, build: RequestBuilder, control: bool
) -> None:
    assert_confined(
        client, world.token, build, granted=world.granted, other=world.other, control=control
    )


def test_listing_without_a_project_filter_stays_inside_the_grant(
    client: TestClient, world: _World
) -> None:
    response = call(client, world.token, ("GET", "/api/documents", None))
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()] == [str(world.granted["document"])]


def test_connector_catalog_needs_only_the_connector_read_scope(
    client: TestClient, db_session: Session, project: Project
) -> None:
    """The catalog documents POST /api/connectors, which any project member may call."""
    member = User(
        email=f"member-{uuid.uuid4().hex[:8]}@test.local",
        display_name="member",
        is_admin=False,
        is_active=True,
    )
    db_session.add(member)
    db_session.commit()
    reader = issue_key(db_session, member, [project.id], ["read:connectors"])
    assert call(client, reader, ("GET", "/api/connectors/types", None)).status_code == 200

    unscoped = issue_key(db_session, member, [project.id], [])
    assert call(client, unscoped, ("GET", "/api/connectors/types", None)).status_code == 403


def test_confinement_does_not_open_the_tenant_wide_connector_hub(
    client: TestClient, world: _World
) -> None:
    response = call(client, world.token, ("GET", "/api/admin/connectors", None))
    assert response.status_code == 403, response.text


def test_a_literal_route_cannot_borrow_a_placeholder_entry(
    client: TestClient, world: _World
) -> None:
    """``/connectors/accounts`` fills ``/connectors/{connector_id}`` but is not that route."""
    project = world.granted["project"]
    accounts = f"/api/connectors/accounts?project_id={project}"
    borrowed = call(client, world.token, ("GET", accounts, None))
    assert borrowed.status_code == 403, borrowed.text
    assert borrowed.json()["detail"] == "This operation is not available to API keys."
    connector_path = f"/api/connectors/{world.granted['connector']}"
    connector = call(client, world.token, ("GET", connector_path, None))
    assert connector.status_code == 200, connector.text
