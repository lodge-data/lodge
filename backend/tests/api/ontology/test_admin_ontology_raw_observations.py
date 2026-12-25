"""API coverage for the raw-observation triage queue (unbound types)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_resolution_observations import OntologyRawObservation
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _observation(
    project: Project,
    *,
    kind: str,
    name: str,
    context: str = "",
    created_at: datetime | None = None,
    resolution_status: str = "unresolved",
    source_asset_id: uuid.UUID | None = None,
) -> OntologyRawObservation:
    return OntologyRawObservation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        observation_kind=kind,
        raw_name=name,
        normalized_name=name.strip().lower(),
        context=context,
        source_asset_kind="document",
        source_asset_id=source_asset_id or uuid.uuid4(),
        resolution_status=resolution_status,
        created_at=created_at or datetime.now(timezone.utc),
    )


def _seed_vendor_group(db_session: Session, project: Project) -> list[uuid.UUID]:
    """Three unresolved entity_type rows for 'Vendor' with distinct sources."""

    base = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    sources = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
    for index, source_id in enumerate(sources):
        db_session.add(
            _observation(
                project,
                kind="entity_type",
                name="Vendor",
                context=f"context {index}" if index < 2 else "",
                created_at=base + timedelta(hours=index),
                source_asset_id=source_id,
            )
        )
    db_session.commit()
    return sources


def test_raw_observation_routes_conceal_inaccessible_projects(user_client: TestClient) -> None:
    listing = user_client.get(
        "/api/admin/ontology/raw-observations",
        params={"project_id": str(uuid.uuid4())},
    )
    counts = user_client.get(
        "/api/admin/ontology/curation-counts",
        params={"project_id": str(uuid.uuid4())},
    )

    assert listing.status_code == 404
    assert counts.status_code == 404


def test_grouped_list_shape_includes_parse_failure_kinds(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    vendor_sources = _seed_vendor_group(db_session, project)
    db_session.add(
        _observation(project, kind="relationship_type", name="supplies", context="A supplies B")
    )
    db_session.add(_observation(project, kind="record_parse_failure", name="roster row"))
    db_session.add(_observation(project, kind="relation_parse_failure", name="coaches"))
    # Resolved rows stay out of the unresolved queue.
    db_session.add(
        _observation(project, kind="entity_type", name="Vendor", resolution_status="resolved")
    )
    db_session.commit()

    response = admin_client.get(
        "/api/admin/ontology/raw-observations",
        params={"project_id": str(project.id)},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["truncated"] is False
    groups = {(g["observation_kind"], g["normalized_name"]): g for g in body["groups"]}
    assert set(groups) == {
        ("entity_type", "vendor"),
        ("relationship_type", "supplies"),
        ("record_parse_failure", "roster row"),
        ("relation_parse_failure", "coaches"),
    }
    # Largest group sorts first.
    assert body["groups"][0]["normalized_name"] == "vendor"

    vendor = groups[("entity_type", "vendor")]
    assert vendor["count"] == 3
    assert vendor["display_name"] == "Vendor"
    assert vendor["first_seen"] < vendor["last_seen"]
    assert sorted(vendor["sample_contexts"]) == ["context 0", "context 1"]
    assert set(vendor["sample_source_asset_ids"]) <= {str(s) for s in vendor_sources}
    assert len(vendor["sample_source_asset_ids"]) == 3


def test_grouped_list_filters_by_kind_and_scopes_to_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_vendor_group(db_session, project)
    db_session.add(_observation(project, kind="relation_parse_failure", name="coaches"))
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()
    db_session.add(_observation(other, kind="entity_type", name="Vendor"))
    db_session.commit()

    filtered = admin_client.get(
        "/api/admin/ontology/raw-observations",
        params={"project_id": str(project.id), "observation_kind": ["entity_type"]},
    )
    multi = admin_client.get(
        "/api/admin/ontology/raw-observations",
        params={
            "project_id": str(project.id),
            "observation_kind": ["entity_type", "relation_parse_failure"],
        },
    )
    other_scope = admin_client.get(
        "/api/admin/ontology/raw-observations",
        params={"project_id": str(other.id)},
    )

    assert filtered.status_code == 200, filtered.text
    assert [g["observation_kind"] for g in filtered.json()["groups"]] == ["entity_type"]
    assert filtered.json()["groups"][0]["count"] == 3
    assert multi.status_code == 200
    assert {g["observation_kind"] for g in multi.json()["groups"]} == {
        "entity_type",
        "relation_parse_failure",
    }
    # The other project sees only its own single-row group.
    assert other_scope.status_code == 200
    assert [g["count"] for g in other_scope.json()["groups"]] == [1]


def test_grouped_list_truncates_at_limit(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    for name in ("alpha", "beta", "gamma"):
        db_session.add(_observation(project, kind="entity_type", name=name))
    db_session.commit()

    response = admin_client.get(
        "/api/admin/ontology/raw-observations",
        params={"project_id": str(project.id), "limit": 2},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["groups"]) == 2
    assert body["truncated"] is True


def test_grouped_list_rejects_unknown_status(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = admin_client.get(
        "/api/admin/ontology/raw-observations",
        params={"project_id": str(project.id), "status": "sideways"},
    )

    assert response.status_code == 422


def test_bind_resolves_every_unresolved_row_in_group(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.modules.ontology import create_type_definition

    _seed_vendor_group(db_session, project)
    db_session.add(_observation(project, kind="entity_type", name="Supplier"))
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="organization",
        display_name="Organization",
        description="An organization.",
    )
    db_session.commit()

    response = admin_client.post(
        "/api/admin/ontology/raw-observations/bind",
        json={
            "project_id": str(project.id),
            "observation_kind": "entity_type",
            "normalized_name": "vendor",
            "canonical_name": "organization",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["updated"] == 3
    assert payload["alias_learned"] is True
    db_session.expire_all()
    bound = db_session.exec(
        select(OntologyRawObservation).where(
            OntologyRawObservation.project_id == project.id,
            OntologyRawObservation.normalized_name == "vendor",
        )
    ).all()
    assert all(row.resolution_status == "resolved" for row in bound)
    assert all(row.canonical_entity_type == "organization" for row in bound)
    assert all(row.canonical_target_kind == "entity_type" for row in bound)
    untouched = db_session.exec(
        select(OntologyRawObservation).where(
            OntologyRawObservation.project_id == project.id,
            OntologyRawObservation.normalized_name == "supplier",
        )
    ).one()
    assert untouched.resolution_status == "unresolved"

    # Re-binding an already-resolved group updates nothing.
    again = admin_client.post(
        "/api/admin/ontology/raw-observations/bind",
        json={
            "project_id": str(project.id),
            "observation_kind": "entity_type",
            "normalized_name": "vendor",
            "canonical_name": "organization",
        },
    )
    assert again.status_code == 200
    assert again.json()["updated"] == 0


def test_bind_relationship_kind_sets_canonical_relationship_type(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.modules.ontology import create_relationship_type

    db_session.add(_observation(project, kind="relation_parse_failure", name="coaches"))
    db_session.add(_observation(project, kind="relation_parse_failure", name="coaches"))
    create_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="coaches_team",
        display_name="Coaches Team",
        from_entity_type="*",
        to_entity_type="*",
        cardinality="many_to_many",
        description="A person coaches a team.",
    )
    db_session.commit()

    response = admin_client.post(
        "/api/admin/ontology/raw-observations/bind",
        json={
            "project_id": str(project.id),
            "observation_kind": "relation_parse_failure",
            "normalized_name": "coaches",
            "canonical_name": "coaches_team",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 2
    db_session.expire_all()
    rows = db_session.exec(
        select(OntologyRawObservation).where(
            OntologyRawObservation.project_id == project.id,
            OntologyRawObservation.normalized_name == "coaches",
        )
    ).all()
    assert all(row.canonical_relationship_type == "coaches_team" for row in rows)
    assert all(row.canonical_entity_type is None for row in rows)
    assert all(row.canonical_target_kind == "relationship_type" for row in rows)


def test_dismiss_resolves_group_as_dismissed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_vendor_group(db_session, project)

    response = admin_client.post(
        "/api/admin/ontology/raw-observations/dismiss",
        json={
            "project_id": str(project.id),
            "observation_kind": "entity_type",
            "normalized_name": "vendor",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 3
    db_session.expire_all()
    rows = db_session.exec(
        select(OntologyRawObservation).where(
            OntologyRawObservation.project_id == project.id,
            OntologyRawObservation.normalized_name == "vendor",
        )
    ).all()
    assert all(row.resolution_status == "resolved" for row in rows)
    assert all(row.canonical_target_kind == "dismissed" for row in rows)
    assert all(row.canonical_entity_type is None for row in rows)


def test_curation_counts_reports_every_queue(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_vendor_group(db_session, project)  # one unbound group (3 rows)
    db_session.add(_observation(project, kind="relation_parse_failure", name="coaches"))
    # entity_property observations are field evidence, not the type queue.
    db_session.add(_observation(project, kind="entity_property", name="jersey number"))
    db_session.add(
        OntologyGraphFactProposal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            proposal_key=f"test:{uuid.uuid4()}",
            fact_kind="profile_fact",
            title="Ada risk tier",
        )
    )
    db_session.add(
        OntologyGraphFactProposal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            proposal_key=f"test:{uuid.uuid4()}",
            fact_kind="profile_fact",
            title="Settled fact",
            status="accepted",
        )
    )
    # The duplicates badge matches the review queue: a proposed decision only
    # counts while BOTH entities are live, so seed one live pair and one
    # orphaned decision (NULL entity ids) that must NOT count.
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "row-1", "identity": {"id": "A1"}},
        trigger_kind="test",
        projector_id="api_test_projector",
        write_scope=f"api_test:{project.id}",
    )
    source = create_entity(db_session, project.id, "person", "Ada", projection_envelope=envelope)
    candidate = create_entity(
        db_session, project.id, "person", "Ada L.", projection_envelope=envelope
    )
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            pair_key="a|b",
            source_entity_id=source.id,
            candidate_entity_id=candidate.id,
            source_kind="learned_resolution",
            evidence_label="name",
            evidence_value="Ada",
        )
    )
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            pair_key="c|d",
            source_kind="learned_resolution",
            evidence_label="name",
            evidence_value="Grace",
        )
    )
    db_session.commit()

    response = admin_client.get(
        "/api/admin/ontology/curation-counts",
        params={"project_id": str(project.id)},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "facts_pending": 1,
        "duplicates_pending": 1,
        "unbound_groups": 3,
        "extractions_pending": 0,
    }
