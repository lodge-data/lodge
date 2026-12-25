from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project

pytestmark = pytest.mark.usefixtures("async_redis")


def test_admin_entity_resolution_audit_returns_claim_readiness(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name="Example paper",
            aliases=[],
            properties={},
            mention_count=1,
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="publication",
            version=1,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["doi"],
            weak_identifier_namespaces=[],
        )
    )
    db_session.commit()

    response = admin_client.post(
        "/api/admin/entity-resolution-audit",
        json={
            "project_id": str(project.id),
            "entity_type_names": ["publication"],
            "sample_size": 0,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["entity_type_count"] == 1
    assert body["summary"]["entity_unique_claim_gap_entities"] == 1
    assert body["summary"]["entity_unique_claim_warning_gap_entities"] == 1
    assert body["summary"]["entity_unique_claim_info_gap_entities"] == 0
    row = body["entity_types"][0]
    assert row["entity_type"] == "publication"
    assert row["contract"]["hard_identifier_namespaces"] == ["doi"]
    assert {"reason": "missing_entity_unique_claims", "count": 1} in row["why_not_merged"]
