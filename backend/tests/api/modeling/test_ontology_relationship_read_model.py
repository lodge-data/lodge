"""API coverage for the shared ontology relationship read model."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.access.users import User
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.relationship_contributions.service import (
    upsert_relationship_contribution,
)
from backend.modules.permissions import add_member
from backend.tests.support.acting_person import acting_as, join_organization
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _auth_user(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
    )


def _seed_relationship(
    session: Session,
    project: Project,
) -> tuple[uuid.UUID, uuid.UUID, EntityRelationship]:
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "account-1", "identity": {"id": "account-1"}},
        trigger_kind="test",
        projector_id="shared_read_model_test",
        write_scope=f"read-model:{project.id}",
        confidence=0.82,
        stage_statuses={"deterministic_relationships": {"status": "completed"}},
    )
    source = create_entity(
        session,
        project.id,
        "person",
        "Ada",
        projection_envelope=envelope,
    )
    target = create_entity(
        session,
        project.id,
        "organization",
        "Lovelace Lab",
        projection_envelope=envelope,
    )
    relationship = create_relationship(
        session,
        project.id,
        source.id,
        target.id,
        "works_at",
        properties={"role": "researcher"},
        projection_envelope=envelope,
    )
    upsert_relationship_contribution(
        session,
        project_id=project.id,
        relationship=relationship,
        contribution_key="row:account-1:works_at",
        relationship_type="works_at",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_properties={"role": "researcher"},
        evidence_locator={
            "cell": {"row_key": "account-1", "column": "employer"},
            "column": "employer",
        },
        evidence_summary="Employer column links Ada to Lovelace Lab.",
        projection_envelope=envelope,
    )
    session.commit()
    session.refresh(source)
    session.refresh(target)
    session.refresh(relationship)
    assert run.id == relationship.projection_run_id
    return source.id, target.id, relationship


def _relationship_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "relationship_type": row["relationship_type"],
        "review_status": row["review_status"],
        "confidence": row["confidence"],
        "source_kind": row["source_kind"],
        "evidence_count": row["evidence_count"],
        "freshness": row["freshness"],
        "source": row["source"],
        "lineage": row["lineage"],
        "locators": row["locators"],
        "evidence": row["evidence"],
        "review": row["review"],
    }


def test_a_restricted_relationship_gates_detail_and_list(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    join_organization(db_session, normal_user, project.tenant_id)
    source_id, _target_id, relationship = _seed_relationship(db_session, project)
    relationship_id = relationship.id
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    keys = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", relationship_id, "staff")
    db_session.commit()

    denied_detail = user_client.get(f"/api/ontology/relationships/{relationship_id}")
    denied_list = user_client.get(
        "/api/ontology/relationships", params={"project_id": str(project.id)}
    )
    denied_entity_detail = user_client.get(f"/api/ontology/entities/{source_id}")
    denied_graph = user_client.get("/api/network/graph", params={"project_id": str(project.id)})

    assert denied_detail.status_code == 404
    assert denied_list.status_code == 200, denied_list.text
    assert denied_list.json() == []
    assert denied_entity_detail.status_code == 200, denied_entity_detail.text
    assert denied_entity_detail.json()["relationships"] == []
    assert denied_entity_detail.json()["relationships_window"]["total"] == 0
    assert denied_graph.status_code == 200, denied_graph.text
    assert denied_graph.json()["edges"] == []

    grant_principal(db_session, keys, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()

    allowed_detail = user_client.get(f"/api/ontology/relationships/{relationship_id}")
    allowed_list = user_client.get(
        "/api/ontology/relationships", params={"project_id": str(project.id)}
    )
    allowed_entity_detail = user_client.get(f"/api/ontology/entities/{source_id}")
    allowed_graph = user_client.get("/api/network/graph", params={"project_id": str(project.id)})

    assert allowed_detail.status_code == 200, allowed_detail.text
    assert [row["id"] for row in allowed_list.json()] == [str(relationship_id)]
    assert [row["id"] for row in allowed_entity_detail.json()["relationships"]] == [
        str(relationship_id)
    ]
    assert [row["id"] for row in allowed_graph.json()["edges"]] == [str(relationship_id)]


def test_relationship_read_model_is_consistent_across_graph_consumers(
    admin_client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    source_id, _target_id, relationship = _seed_relationship(db_session, project)
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    profile_response = admin_client.get(f"/api/ontology/entities/{source_id}")
    assert profile_response.status_code == 200, profile_response.text
    profile_relationship = profile_response.json()["relationships"][0]

    network_response = admin_client.get(f"/api/network/entity/{source_id}?project_id={project.id}")
    assert network_response.status_code == 200, network_response.text
    network_relationship = network_response.json()["relationships"][0]

    graph_response = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert graph_response.status_code == 200, graph_response.text
    graph_edge = next(
        edge for edge in graph_response.json()["edges"] if edge["id"] == str(relationship.id)
    )

    detail_response = admin_client.get(f"/api/ontology/relationships/{relationship.id}")
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()

    tool = QueryOntologyTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth_user(admin_user),
    )
    with acting_as(admin_user, project.tenant_id):
        tool_payload = tool._execute_sync({"name_query": "Ada", "include_relationships": True})
    chat_relationship = tool_payload["entities"][0]["relationships"][0]

    expected = {
        "id": str(relationship.id),
        "relationship_type": "works_at",
        "review_status": "accepted",
        "confidence": 0.82,
        "source_kind": "datatable",
        "evidence_count": 1,
        "freshness": {
            "status": "fresh",
            "source_kind": "datatable",
            "last_updated_at": profile_relationship["freshness"]["last_updated_at"],
            "active_evidence_count": 1,
            "stale_evidence_count": 0,
        },
        "source": {
            "asset_kind": "datatable",
            "asset_id": str(project.id),
            "materialization_id": None,
            "locator": {"row_key": "account-1", "identity": {"id": "account-1"}},
        },
        "lineage": {
            "projection_run_id": str(relationship.projection_run_id),
            "projector_id": "shared_read_model_test",
            "write_scope": f"read-model:{project.id}",
        },
        "locators": {
            "source": {"row_key": "account-1", "identity": {"id": "account-1"}},
            "output": {"relationship_id": str(relationship.id)},
            "evidence": [
                {
                    "cell": {"row_key": "account-1", "column": "employer"},
                    "column": "employer",
                }
            ],
        },
        "evidence": [
            {
                "id": profile_relationship["evidence"][0]["id"],
                "source": {
                    "asset_kind": "datatable",
                    "asset_id": str(project.id),
                    "materialization_id": None,
                    "locator": {"row_key": "account-1", "identity": {"id": "account-1"}},
                },
                "evidence_locator": {
                    "cell": {"row_key": "account-1", "column": "employer"},
                    "column": "employer",
                },
                "evidence_summary": "Employer column links Ada to Lovelace Lab.",
                "output_locator": None,
                "projector_id": "shared_read_model_test",
                "write_scope": f"read-model:{project.id}",
                "confidence": 0.82,
                "review_status": "accepted",
                "status": "active",
                "created_at": profile_relationship["evidence"][0]["created_at"],
                "updated_at": profile_relationship["evidence"][0]["updated_at"],
            }
        ],
        "review": {
            "status": "accepted",
            "proposal_count": 0,
            "statuses": [],
            "proposals": [],
        },
    }
    assert _relationship_snapshot(profile_relationship) == expected
    assert _relationship_snapshot(network_relationship) == expected
    assert _relationship_snapshot(chat_relationship) == expected
    assert graph_edge["source"] == str(source_id)
    assert graph_edge["relationship_source"] == expected["source"]
    assert graph_edge["freshness"] == expected["freshness"]
    assert graph_edge["locators"] == expected["locators"]
    assert graph_edge["lineage"] == expected["lineage"]
    assert graph_edge["evidence"] == expected["evidence"]
    assert graph_edge["review"] == expected["review"]
    assert graph_edge["evidence_count"] == 1
    assert graph_edge["review_status"] == "accepted"
    assert graph_edge["confidence"] == 0.82
    assert detail["projection"]["freshness"]["status"] == "fresh"
    assert detail["contributions"][0]["evidence_summary"] == (
        "Employer column links Ada to Lovelace Lab."
    )
    assert detail["review_summary"]["proposal_count"] == 0


def test_relationship_graph_handles_mixed_freshness_timestamp_timezones(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _source_id, _target_id, relationship = _seed_relationship(db_session, project)
    contribution = db_session.scalar(
        select(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.relationship_id) == relationship.id,
        )
    )
    assert contribution is not None

    relationship.updated_at = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    contribution.updated_at = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    db_session.add(relationship)
    db_session.add(contribution)
    db_session.commit()
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    graph_response = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert graph_response.status_code == 200, graph_response.text
    graph_edge = next(
        edge for edge in graph_response.json()["edges"] if edge["id"] == str(relationship.id)
    )
    assert graph_edge["freshness"]["status"] == "fresh"
    assert graph_edge["freshness"]["last_updated_at"].startswith("2026-01-02T12:00:00")
