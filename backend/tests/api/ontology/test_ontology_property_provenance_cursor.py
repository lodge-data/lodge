"""Stable keyset pagination coverage for property provenance evidence."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run

pytestmark = pytest.mark.api


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={"risk_score": 83},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _projection_envelope(session: Session, project: Project) -> ProjectionEnvelope:
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_projector",
        write_scope=f"test:{project.id}",
    )
    return envelope


def test_property_provenance_cursor_pages_are_stable_and_complete(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    envelope = _projection_envelope(db_session, project)
    original_ids: set[str] = set()
    for index in range(105):
        record_entity_property_provenance(
            db_session,
            project_id=project.id,
            entity_id=entity.id,
            property_name="risk_score",
            value=index,
            source_kind=AssetKind.DATATABLE,
            source_id=uuid.uuid4(),
            source_locator={"row_key": f"row-{index}"},
            tenant_id=project.tenant_id,
            projection_envelope=envelope,
        )
    tie_timestamp = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    for row in db_session.exec(
        select(OntologyPropertyProvenance).where(
            OntologyPropertyProvenance.entity_id == entity.id,
            OntologyPropertyProvenance.property_name == "risk_score",
        )
    ):
        row.created_at = tie_timestamp
        row.updated_at = tie_timestamp
    db_session.commit()

    first_page_aggregate_queries: list[str] = []

    def record_first_page_aggregate(
        _conn: object,
        _cursor: object,
        statement: str,
        *_args: object,
    ) -> None:
        normalized = " ".join(statement.lower().split())
        if "ontology_property_provenance" in normalized and "count(" in normalized:
            first_page_aggregate_queries.append(normalized)

    event.listen(db_session.get_bind(), "before_cursor_execute", record_first_page_aggregate)
    try:
        first = admin_client.get(
            f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance"
        )
    finally:
        event.remove(
            db_session.get_bind(),
            "before_cursor_execute",
            record_first_page_aggregate,
        )
    assert first.status_code == 200
    first_body = first.json()
    original_ids.update(record["id"] for record in first_body["records"])
    assert len(first_body["records"]) == 50
    assert "summary" not in first_body
    assert "total" not in first_body["pagination"]
    assert first_body["pagination"]["summary_status"] == "unavailable_profile_refresh"
    assert first_page_aggregate_queries == []
    assert first_body["pagination"]["has_more"] is True
    assert first_body["pagination"]["next_cursor"]

    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value=999,
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        source_locator={"row_key": "concurrent"},
        tenant_id=project.tenant_id,
        projection_envelope=envelope,
    )
    db_session.commit()

    fresh = admin_client.get(f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance")
    assert fresh.status_code == 200
    assert fresh.json()["records"][0]["source"]["locator"]["row_key"] == "concurrent"

    cursor = first_body["pagination"]["next_cursor"]
    pages = 1
    continuation_aggregate_queries: list[str] = []

    def record_provenance_aggregate(
        _conn: object,
        _cursor: object,
        statement: str,
        *_args: object,
    ) -> None:
        normalized = " ".join(statement.lower().split())
        if "ontology_property_provenance" in normalized and "count(" in normalized:
            continuation_aggregate_queries.append(normalized)

    event.listen(db_session.get_bind(), "before_cursor_execute", record_provenance_aggregate)
    try:
        while cursor is not None:
            response = admin_client.get(
                f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance",
                params={"cursor": cursor},
            )
            assert response.status_code == 200
            body = response.json()
            assert "summary" not in body
            assert "total" not in body["pagination"]
            page_ids = [record["id"] for record in body["records"]]
            assert original_ids.isdisjoint(page_ids)
            original_ids.update(page_ids)
            cursor = body["pagination"]["next_cursor"]
            pages += 1
    finally:
        event.remove(
            db_session.get_bind(),
            "before_cursor_execute",
            record_provenance_aggregate,
        )

    assert pages == 3
    assert len(original_ids) == 105
    assert continuation_aggregate_queries == []


def test_property_provenance_first_page_uses_fresh_exact_profile_summary(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    envelope = _projection_envelope(db_session, project)
    for index in range(3):
        record_entity_property_provenance(
            db_session,
            project_id=project.id,
            entity_id=entity.id,
            property_name="risk_score",
            value=index,
            source_kind=AssetKind.DATATABLE,
            source_id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            projection_envelope=envelope,
        )
    db_session.add(
        EntityProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            display_name=entity.canonical_name,
            source_fingerprint="cached",
            provenance_summary={
                "property_summaries": {
                    "risk_score": {
                        "property_name": "risk_score",
                        "evidence_count": 3,
                        "source_kinds": ["datatable"],
                        "has_conflict": True,
                        "statuses": ["active"],
                        "latest_recorded_at": "2026-01-01T00:00:00",
                    }
                }
            },
        )
    )
    db_session.commit()

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["evidence_count"] == 3
    assert body["pagination"]["total"] == 3
    assert "summary_status" not in body["pagination"]


def test_property_provenance_excludes_malformed_cross_scope_evidence(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    other_project = Project(
        name="Other project",
        owner_id=project.owner_id,
        tenant_id=uuid.uuid4(),
    )
    db_session.add(other_project)
    db_session.flush()
    other_entity = _entity(db_session, other_project)
    other_entity.tenant_id = other_project.tenant_id
    other_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Other branch",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": 1},
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all([other_branch, revision, project])
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=entity.id,
            member_entity_id=other_entity.id,
            membership_status="merged",
        )
    )

    visible = record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value="visible",
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        projection_envelope=_projection_envelope(db_session, project),
    )
    with (
        pytest.raises(IntegrityError, match="access parent belongs to another project"),
        db_session.begin_nested(),
    ):
        record_entity_property_provenance(
            db_session,
            project_id=other_project.id,
            entity_id=entity.id,
            property_name="risk_score",
            value="wrong-project",
            source_kind=AssetKind.DATATABLE,
            source_id=uuid.uuid4(),
            tenant_id=other_project.tenant_id,
            projection_envelope=_projection_envelope(db_session, other_project),
        )
        db_session.flush()
    wrong_branch = record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value="wrong-branch",
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        projection_envelope=_projection_envelope(db_session, project),
    )
    record_entity_property_provenance(
        db_session,
        project_id=other_project.id,
        entity_id=other_entity.id,
        property_name="risk_score",
        value="foreign-member",
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        tenant_id=other_project.tenant_id,
        projection_envelope=_projection_envelope(db_session, other_project),
    )
    db_session.flush()
    db_session.execute(
        text(
            "UPDATE ontology_property_provenance "
            "SET project_branch_id = :branch_id WHERE id = :row_id"
        ),
        {"branch_id": other_branch.id, "row_id": wrong_branch.id},
    )
    db_session.commit()

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["summary_status"] == "unavailable_profile_refresh"
    assert [row["id"] for row in body["records"]] == [str(visible.id)]


@pytest.mark.parametrize(
    "cursor",
    [
        "a",
        "!!!!",
        base64.urlsafe_b64encode(b"\xff").decode("ascii"),
        base64.urlsafe_b64encode(b"{}").decode("ascii"),
        base64.urlsafe_b64encode(b"[1, 2]").decode("ascii"),
        base64.urlsafe_b64encode(b'["2026-01-01T00:00:00", {}]').decode("ascii"),
        base64.urlsafe_b64encode(
            b'["2026-01-01T00:00:00+00:00", "00000000-0000-4000-8000-000000000001"]'
        ).decode("ascii"),
    ],
)
def test_property_provenance_rejects_malformed_cursor(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
    cursor: str,
) -> None:
    entity = _entity(db_session, project)
    db_session.commit()
    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance",
        params={"cursor": cursor},
    )
    assert response.status_code == 422
