"""Operational runtime pages return every visible record exactly once."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.runtime_view import build_operations_runtime

pytestmark = pytest.mark.integration

RECORD_COUNT = 8
PAGE_LIMIT = 3
# The oldest records carry pending approvals, so in newest-first order they
# sort onto the last page: the case where a pending-first page 1 displaced
# ordinary records that no later page ever returned.
PENDING_COUNT = 3


def _definition(project: Project) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="pipeline_deal",
        display_name="Pipeline deal",
        stratum=STRATUM_OPERATIONAL,
        operational_config={
            "enabled": True,
            "initial_state": "open",
            "states": [{"name": "open", "display_name": "Open"}],
        },
    )


def _seed(session: Session, project: Project, actor: User) -> tuple[list[Entity], list[Entity]]:
    definition = _definition(project)
    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    records = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=definition.name,
            canonical_name=f"Deal {index}",
            properties={},
            created_at=base_time + timedelta(minutes=index),
            updated_at=base_time + timedelta(minutes=index),
        )
        for index in range(RECORD_COUNT)
    ]
    session.add(definition)
    session.add_all(records)
    session.flush()
    operation_type = create_operation_type(
        session,
        project=project,
        name="approve_deal",
        display_name="Approve deal",
        target_entity_type=definition.name,
        allowed_source_states=["open"],
        resulting_state="open",
        approval_policy={"requires_approval": True},
        actor_id=actor.id,
    )
    pending = records[:PENDING_COUNT]
    for record in pending:
        create_operation_run(
            session,
            operation_type=operation_type,
            target_entity=record,
            parameters={},
            actor_id=actor.id,
            proposed_by_kind="agent",
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    session.commit()
    return records, pending


def test_operational_runtime_pages_return_every_record_once(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    records, pending = _seed(db_session, project, admin_user)

    seen: list[str] = []
    pending_counts: dict[str, int] = {}
    offset: int | None = 0
    pages = 0
    while offset is not None:
        response = admin_client.get(
            "/api/ontology/operational-runtime",
            params={"project_id": str(project.id), "limit": PAGE_LIMIT, "offset": offset},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == RECORD_COUNT
        assert len(body["objects"]) <= PAGE_LIMIT
        for item in body["objects"]:
            seen.append(item["id"])
            pending_counts[item["id"]] = item["pending_approval_count"]
        offset = body["next_offset"]
        assert body["has_more"] is (offset is not None)
        pages += 1
        assert pages <= RECORD_COUNT, "paging must terminate"

    assert len(seen) == len(set(seen)), "no record may appear on two pages"
    assert set(seen) == {str(record.id) for record in records}
    # Pending work stays visible per record without reordering the pages.
    assert {entity_id for entity_id, count in pending_counts.items() if count} == {
        str(record.id) for record in pending
    }


def test_workspace_priority_view_puts_pending_first_and_does_not_offer_an_offset(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace_res = admin_client.get(f"/api/ontology-workspaces/{project.id}")
    assert workspace_res.status_code == 200, workspace_res.text
    _records, pending = _seed(db_session, project, admin_user)

    response = admin_client.get(
        f"/api/ontology-workspaces/{workspace_res.json()['id']}/runtime",
        params={"limit": PAGE_LIMIT},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert {item["id"] for item in body["objects"]} == {str(record.id) for record in pending}
    assert body["truncated"] is True
    assert body["has_more"] is True
    # Offsets count the newest-first order; this reordered view is not a page of it.
    assert body["next_offset"] is None


def test_priority_view_rejects_an_offset(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
        pytest.raises(ValueError, match="first page"),
    ):
        build_operations_runtime(
            db_session,
            project=project,
            entity_types=[_definition(project)],
            limit=PAGE_LIMIT,
            offset=PAGE_LIMIT,
            prioritize_pending=True,
        )
