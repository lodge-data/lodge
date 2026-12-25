from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type


def test_runtime_prioritizes_pending_and_searches_beyond_limit(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace_res = admin_client.get(f"/api/ontology-workspaces/{project.id}")
    assert workspace_res.status_code == 200, workspace_res.text
    workspace = workspace_res.json()

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="exposure_case",
            display_name="Exposure Case",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "computed",
                "states": [{"name": "computed", "display_name": "Computed"}],
            },
        )
    )
    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    pending = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="exposure_case",
        canonical_name="Pending concentration review",
        properties={},
        created_at=base_time,
        updated_at=base_time,
    )
    searchable = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="exposure_case",
        canonical_name="Prairieville exposure",
        properties={},
        created_at=base_time + timedelta(minutes=1),
        updated_at=base_time + timedelta(minutes=1),
    )
    newest = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="exposure_case",
        canonical_name="Newest ordinary exposure",
        properties={},
        created_at=base_time + timedelta(minutes=2),
        updated_at=base_time + timedelta(minutes=2),
    )
    db_session.add_all([pending, searchable, newest])
    db_session.flush()
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="review_concentration",
        display_name="Review concentration",
        target_entity_type="exposure_case",
        allowed_source_states=["computed"],
        resulting_state="computed",
        approval_policy={"requires_approval": True},
        actor_id=admin_user.id,
    )
    create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=pending,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    default_res = admin_client.get(
        f"/api/ontology-workspaces/{workspace['id']}/runtime",
        params={"entity_type": "exposure_case", "limit": 1},
    )
    assert default_res.status_code == 200, default_res.text
    assert [item["canonical_name"] for item in default_res.json()["objects"]] == [
        "Pending concentration review"
    ]

    search_res = admin_client.get(
        f"/api/ontology-workspaces/{workspace['id']}/runtime",
        params={"entity_type": "exposure_case", "query": "prairieville", "limit": 1},
    )
    assert search_res.status_code == 200, search_res.text
    assert [item["canonical_name"] for item in search_res.json()["objects"]] == [
        "Prairieville exposure"
    ]
    assert search_res.json()["truncated"] is False
