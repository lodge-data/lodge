"""API coverage for entity profile read/update surfaces."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import (
    OntologyPropertyProvenance,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
)
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.permissions.role_lookup import role_id_for_key


def _envelope(session: Session, project: Project):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "api-row", "identity": {"id": "api"}},
        trigger_kind="api_test",
        projector_id="api_entity_projector",
        write_scope=f"api:{project.id}",
        stage_statuses={"entity_projection": {"status": "running"}},
    )[1]


def _seed_entity(db_session: Session, project: Project):
    entity = create_entity(
        db_session,
        project.id,
        "account",
        "Harbor City Bank",
        {"region": "Midwest"},
        context="Commercial banking account",
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()
    return entity


def _grant_project_viewer(db_session: Session, project: Project, user: User) -> None:
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()


def _record_region_provenance(
    db_session: Session,
    project: Project,
    *,
    entity_id: uuid.UUID,
    value: str,
    row_key: str,
) -> None:
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity_id,
        property_name="region",
        value=value,
        source_kind=AssetKind.DATATABLE,
        source_id=project.id,
        tenant_id=project.tenant_id,
        source_locator={"row_key": row_key, "identity": {"id": row_key}},
        projection_envelope=_envelope(db_session, project),
    )


def test_get_entity_includes_consolidated_profile(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)

    response = admin_client.get(f"/api/ontology/entities/{entity.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["canonical_name"] == "Harbor City Bank"
    assert body["profile"]["display_name"] == "Harbor City Bank"
    assert body["profile"]["summary"] == "Commercial banking account"
    assert body["profile"]["freshness"]["status"] == "fresh"
    assert body["profile"]["properties"]["region"] == "Midwest"


def test_get_entity_aggregates_active_component_profile_evidence(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    canonical = _seed_entity(db_session, project)
    member = create_entity(
        db_session,
        project.id,
        "account",
        "Harbor City Bank member record",
        {"region": "Central"},
        context="Second source record",
        projection_envelope=_envelope(db_session, project),
    )
    _record_region_provenance(
        db_session,
        project,
        entity_id=canonical.id,
        value="Midwest",
        row_key="canonical",
    )
    _record_region_provenance(
        db_session,
        project,
        entity_id=member.id,
        value="Central",
        row_key="member",
    )
    baseline = ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="resolution_run",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = admin_client.get(f"/api/ontology/entities/{canonical.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["merged_record_count"] == 2
    region_claim = next(
        group for group in body["profile"]["claim_groups"] if group["property_name"] == "region"
    )
    assert region_claim["evidence_count"] == 2
    assert region_claim["has_conflict"] is True
    assert body["property_provenance"]["region"]["evidence_count"] == 2
    provenance = admin_client.get(
        f"/api/ontology/entities/{canonical.id}/properties/region/provenance"
    )
    assert provenance.status_code == 200
    assert len(provenance.json()["records"]) == 2


def test_get_entity_lists_sources_from_every_active_component_member(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    canonical = _seed_entity(db_session, project)
    member = create_entity(
        db_session,
        project.id,
        "account",
        "Harbor City Bank member record",
        {},
        projection_envelope=_envelope(db_session, project),
    )
    canonical_document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Canonical evidence.pdf",
        source_path="canonical-evidence.pdf",
    )
    member_document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Member evidence.pdf",
        source_path="member-evidence.pdf",
    )
    db_session.add(canonical_document)
    db_session.add(member_document)
    db_session.flush()
    canonical.source_documents = [str(canonical_document.id)]
    member.source_documents = [str(member_document.id)]
    db_session.add(canonical)
    db_session.add(member)
    db_session.add(
        EntityDocumentContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            document_id=member_document.id,
            entity_id=member.id,
            mention_count=1,
        )
    )
    baseline = ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="resolution_run",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = admin_client.get(f"/api/ontology/entities/{canonical.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["source_documents"] == [
        str(canonical_document.id),
        str(member_document.id),
    ]
    assert [source["title"] for source in body["sources"]] == [
        "Canonical evidence.pdf",
        "Member evidence.pdf",
    ]


def test_get_entity_withholds_a_protected_property_everywhere(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """A protected value is absent from the record, its profile, claims and summary.

    The value moves to the policed protected-value store, so an uncleared reader
    receives no placeholder that a form could submit back, and the summary that
    quotes it is withheld with it.
    """
    import uuid

    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import (
        AccessRequirements,
        ScopeRequirement,
    )
    from backend.tests.support.guest_access import define_dimension, owner_role

    entity = create_entity(
        db_session,
        project.id,
        "account",
        "North Harbor",
        {
            "region": "Midwest",
            "risk_score": 91,
        },
        context="Commercial banking account with risk score 91",
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()
    restricted = define_dimension(db_session, project, "risk", ["analyst"])
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {
                "risk_score": AccessRequirements(
                    frozenset(
                        {
                            ScopeRequirement(
                                restricted.dimension, frozenset({restricted.keys["analyst"]})
                            )
                        }
                    )
                )
            },
        )
    db_session.commit()
    _grant_project_viewer(db_session, project, normal_user)

    response = user_client.get(f"/api/ontology/entities/{entity.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert "risk_score" not in body["properties"]
    assert body["properties"]["region"] == "Midwest"
    assert body["context_summary"] == ""
    profile = body["profile"] or {}
    assert "risk_score" not in profile.get("properties", {})
    assert all(group["property_name"] != "risk_score" for group in profile.get("claim_groups", []))
    assert "91" not in str(body)


def test_patch_entity_profile_preserves_user_edits(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)

    response = admin_client.patch(
        f"/api/ontology/entities/{entity.id}/profile",
        json={
            "display_name": "Harbor City Bank NA",
            "summary": "User reviewed account profile",
            "aliases": ["HCB", "Harbor City"],
            "properties": {"region": "Central"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["display_name"] == "Harbor City Bank NA"
    assert body["summary"] == "User reviewed account profile"
    assert body["properties"]["region"] == "Central"
    assert set(body["user_edits"]["fields"]) >= {
        "display_name",
        "summary",
        "aliases",
        "properties.region",
    }
    db_session.refresh(entity)
    assert entity.canonical_name == "Harbor City Bank NA"
    assert entity.context_summary == "User reviewed account profile"
    assert entity.aliases == ["HCB", "Harbor City"]
    assert entity.properties["region"] == "Central"

    provenance = list(
        db_session.scalars(
            select(OntologyPropertyProvenance)
            .where(OntologyPropertyProvenance.entity_id == entity.id)
            .where(OntologyPropertyProvenance.projector_id == "manual_graph_fact_assertion")
        ).all()
    )
    assert {row.property_name for row in provenance} == {
        "canonical_name",
        "context_summary",
        "aliases",
        "region",
    }
    assert {row.review_status for row in provenance} == {"manual_asserted"}
    assert {row.emitter["actor_email"] for row in provenance} == {"admin@test.local"}
    assert all(row.emitter["previous_value_fingerprint"] for row in provenance)

    run = db_session.get(OntologyProjectionRun, provenance[0].projection_run_id)
    assert run is not None
    assert run.status == "completed"
    assert run.trigger_kind == "manual_entity_profile_edit"
    assert run.actor_id is not None

    audit = db_session.scalar(
        select(AuditLog)
        .where(AuditLog.event_type == "ontology.entity_profile.update")
        .where(AuditLog.target_id == str(entity.id))
        .order_by(AuditLog.created_at.desc())
    )
    assert audit is not None
    assert audit.actor_email == "admin@test.local"
    assert audit.details["projection_run_id"] == str(run.id)
    assert audit.details["fields"] == ["display_name", "summary", "aliases", "properties"]
    assert audit.details["property_names"] == ["region"]
    assert audit.details["value_fingerprints"]["aliases"]["before"]
    assert audit.details["value_fingerprints"]["region"]["before"]
    assert audit.details["value_fingerprints"]["region"]["after"]


def test_patch_entity_profile_rejects_too_many_property_overrides(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)

    response = admin_client.patch(
        f"/api/ontology/entities/{entity.id}/profile",
        json={"properties": {f"k{i}": i for i in range(201)}},
    )

    assert response.status_code == 422
    assert "at most 200" in response.json()["detail"]
