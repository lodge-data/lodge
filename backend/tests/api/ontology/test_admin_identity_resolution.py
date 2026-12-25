from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    EntityIdentifierClaim,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution import (
    normalize_identifier_value,
    seed_identity_namespaces,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_tenant_admin_cannot_patch_global_identity_namespace(
    admin_client: TestClient,
    admin_user,
    db_session: Session,
    provisioned_tenant,
) -> None:
    namespaces = seed_identity_namespaces(db_session, tenant_id=None)
    doi_namespace = next(namespace for namespace in namespaces if namespace.name == "doi")
    admin_user.tenant_id = provisioned_tenant.id
    db_session.add(admin_user)
    db_session.commit()

    response = admin_client.patch(
        f"/api/admin/identity-namespaces/{doi_namespace.id}",
        json={"display_name": "Tenant Mutated DOI"},
    )

    assert response.status_code == 404
    db_session.refresh(doi_namespace)
    assert doi_namespace.display_name != "Tenant Mutated DOI"


def test_resolution_contract_crud_validates_strategy(
    admin_client: TestClient,
    project: Project,
) -> None:
    invalid = admin_client.post(
        "/api/admin/entity-resolution-contracts",
        json={
            "project_id": str(project.id),
            "entity_type_name": "person",
            "strategy": "deterministic_only",
            "hard_identifier_namespaces": [],
            "weak_identifier_namespaces": [],
        },
    )
    assert invalid.status_code == 422
    assert "hard identifier namespace or an entity-unique composite key" in invalid.json()["detail"]

    invalid_profile = admin_client.post(
        "/api/admin/entity-resolution-contracts",
        json={
            "project_id": str(project.id),
            "entity_type_name": "person",
            "strategy": "deterministic_only",
            "resolution_profile": "llm_magic",
            "hard_identifier_namespaces": ["orcid"],
        },
    )
    assert invalid_profile.status_code == 422
    assert "unknown resolution_profile" in invalid_profile.json()["detail"]

    out_of_range = admin_client.post(
        "/api/admin/entity-resolution-contracts",
        json={
            "project_id": str(project.id),
            "entity_type_name": "person",
            "strategy": "probabilistic_auto",
            "auto_apply_confidence": 1.5,
        },
    )
    assert out_of_range.status_code == 422

    created = admin_client.post(
        "/api/admin/entity-resolution-contracts",
        json={
            "project_id": str(project.id),
            "entity_type_name": "person",
            "strategy": "deterministic_only",
            "resolution_profile": "agentic_comprehensive",
            "hard_identifier_namespaces": ["orcid"],
            "weak_identifier_namespaces": [],
            "qa_sample_size": 25,
            "auto_apply_confidence": 0.85,
            "review_mode": "llm",
            "candidate_storage_policy": {"mode": "aggregate_first", "store_review_samples": True},
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["strategy"] == "deterministic_only"
    assert body["resolution_profile"] == "agentic_comprehensive"
    assert body["resolution_profile_manifest"]["merge_authority"] == (
        "entity_resolution_contract_and_graph_revision_activation"
    )
    assert body["hard_identifier_namespaces"] == ["orcid"]
    assert body["qa_sample_size"] == 25
    assert body["auto_apply_confidence"] == 0.85
    assert body["review_mode"] == "llm"

    patched = admin_client.patch(
        f"/api/admin/entity-resolution-contracts/{body['id']}",
        json={
            "strategy": "disabled",
            "resolution_profile": "structured_deterministic",
            "hard_identifier_namespaces": [],
            "qa_sample_size": 0,
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["version"] == 2
    assert patched.json()["strategy"] == "disabled"
    assert patched.json()["resolution_profile"] == "structured_deterministic"
    # Omitting auto_apply_confidence / review_mode on update preserves the stored values.
    assert patched.json()["auto_apply_confidence"] == 0.85
    assert patched.json()["review_mode"] == "llm"


def test_resolution_scoring_options_expose_model_identity_not_serving_location(
    admin_client: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.identity_resolution import scoring_models

    model_id = uuid.uuid4()
    version_id = uuid.uuid4()
    deployment_id = uuid.uuid4()
    card_id = uuid.uuid4()

    monkeypatch.setattr(
        scoring_models,
        "list_ready_resolution_models",
        lambda _session, *, project_id: [
            scoring_models.ReadyResolutionModel(
                model_id=model_id,
                display_name="Lodge M3 Resolution",
                render_version=7,
                served_model_id="m3-distill-prod-v1",
                model_version_id=version_id,
                deployment_id=deployment_id,
                model_card_id=card_id,
                is_default=True,
            )
        ],
    )

    response = admin_client.get(
        f"/api/admin/entity-resolution-contracts/scoring-options?project_id={project.id}"
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "formula_available": True,
        "identifier_namespaces": [],
        "configured_models": [
            {
                "id": str(model_id),
                "display_name": "Lodge M3 Resolution",
                "render_version": 7,
                "served_model_id": "m3-distill-prod-v1",
                "model_version_id": str(version_id),
                "deployment_id": str(deployment_id),
                "model_card_id": str(card_id),
                "is_default": True,
                "status": "ready",
            }
        ],
        "configured_model_status": "ready",
    }
    assert "gpu.internal" not in response.text


def test_resolution_scoring_options_include_active_mapping_identity_columns(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.identity_resolution import scoring_models

    monkeypatch.setattr(
        scoring_models,
        "list_ready_resolution_models",
        lambda _session, *, project_id: [],
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Games",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "gameid", "type": "TEXT"}],
    )
    game_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Games v1",
        schema_fingerprint=uuid.uuid4().hex,
        mapping_config={
            "entity_type": "game",
            "identity_columns": ["gameid", "court_metrics_game_id"],
            "property_mappings": [],
        },
    )
    db_session.add_all([table, game_mapping])
    db_session.commit()

    response = admin_client.get(
        "/api/admin/entity-resolution-contracts/scoring-options",
        params={"project_id": str(project.id), "entity_type_name": "game"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["identifier_namespaces"] == [
        "court_metrics_game_id",
        "gameid",
    ]


def _seed_two_org_resolution_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    *,
    left_name: str,
    right_name: str,
    ror_raw_value: str,
) -> tuple[Entity, Entity, dict]:
    """Two org entities sharing a ROR claim, resolved through the admin API."""

    namespaces = seed_identity_namespaces(db_session, tenant_id=None)
    ror_namespace = next(namespace for namespace in namespaces if namespace.name == "ror_id")
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=left_name,
        aliases=[],
        properties={},
        mention_count=5,
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=right_name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add_all([left, right])
    db_session.flush()
    normalized = normalize_identifier_value("ror_id", ror_raw_value)
    # The right claim uses the bare identifier so the pair also exercises
    # raw-value normalization variance.
    raw_values = {left.id: ror_raw_value, right.id: ror_raw_value.rsplit("/", 1)[-1]}
    db_session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="organization",
                namespace_id=ror_namespace.id,
                namespace_name="ror_id",
                raw_value=raw_values[entity.id],
                normalized_value=normalized,
                validation_status=IDENTIFIER_CLAIM_VALID,
            )
            for entity in (left, right)
        ]
    )
    db_session.commit()

    contract_response = admin_client.post(
        "/api/admin/entity-resolution-contracts",
        json={
            "project_id": str(project.id),
            "entity_type_name": "organization",
            "strategy": "deterministic_only",
            "hard_identifier_namespaces": ["ror_id"],
            "weak_identifier_namespaces": [],
        },
    )
    assert contract_response.status_code == 201, contract_response.text
    run_response = admin_client.post(
        "/api/admin/entity-resolution-runs",
        json={
            "project_id": str(project.id),
            "contract_id": contract_response.json()["id"],
            "apply_auto_merge": True,
            "run_to_convergence": False,
        },
    )
    assert run_response.status_code == 201, run_response.text
    run_id = uuid.UUID(run_response.json()["id"])
    assert run_response.json()["status"] == "queued"
    assert execute_queued_resolution_run(db_session, run_id=run_id) is not None
    completed = admin_client.get(f"/api/admin/entity-resolution-runs/{run_id}")
    assert completed.status_code == 200, completed.text
    return left, right, completed.json()


def test_resolution_run_revision_export_activation_and_rollback(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    left, right, run = _seed_two_org_resolution_run(
        admin_client,
        db_session,
        project,
        left_name="Lovelace Research Institute",
        right_name="Lovelace Research Inst.",
        ror_raw_value="https://ror.org/03yrm5c26",
    )
    assert run["status"] == "completed"
    assert run["counts"]["candidates_generated"] == 1
    assert run["counts"]["candidates_stored"] == 0
    assert run["counts"]["candidates_compacted"] == 0
    assert run["counts"]["auto_merge"] == 1
    assert run["counts"]["review_samples_stored"] == 0
    storage = run["metadata_json"]["candidate_summary"]["candidate_storage"]
    assert storage["generated"] == 1
    assert storage["retained"] == 0
    assert storage["compacted"] == 0
    revision_id = run["metadata_json"]["graph_revision_id"]
    assert revision_id is not None

    samples = admin_client.get(f"/api/admin/entity-resolution-runs/{run['id']}/samples")
    assert samples.status_code == 200, samples.text
    assert samples.json() == []

    clusters = admin_client.get(f"/api/admin/entity-resolution-runs/{run['id']}/clusters")
    assert clusters.status_code == 200, clusters.text
    cluster = clusters.json()[0]
    assert cluster["canonical_entity_id"] == str(left.id)
    assert set(cluster["member_entity_ids"]) == {str(left.id), str(right.id)}

    revisions = admin_client.get(
        "/api/admin/entity-graph-revisions",
        params={"project_id": str(project.id)},
    )
    assert revisions.status_code == 200, revisions.text
    revisions_by_source = {row["source_kind"]: row for row in revisions.json()}
    baseline_id = revisions_by_source["baseline"]["id"]
    assert revisions_by_source["entity_resolution_run"]["id"] == revision_id

    exported = admin_client.post(
        f"/api/admin/entity-graph-revisions/{revision_id}/export",
        params={"include_memberships": "true", "limit": "10"},
    )
    assert exported.status_code == 200, exported.text
    export_body = exported.json()
    assert export_body["manifest"]["contract_strategy"] == "deterministic_only"
    assert export_body["membership_mode"] == "canonical_overrides"
    # Only the merged record's override is stored, and the count covers exactly the
    # rows the caller may see.
    assert export_body["membership_count"] == 1
    assert len(export_body["memberships"]) == 1
    assert export_body["memberships"][0]["member_entity_id"] == str(right.id)

    activated = admin_client.post(f"/api/admin/entity-graph-revisions/{revision_id}/activate")
    assert activated.status_code == 200, activated.text
    assert activated.json()["status"] == "active"
    db_session.expire_all()
    refreshed_right = db_session.get(Entity, right.id)
    assert refreshed_right is not None
    assert refreshed_right.archived_at is not None

    rolled_back = admin_client.post(f"/api/admin/entity-graph-revisions/{baseline_id}/rollback-to")
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["status"] == "active"
    db_session.expire_all()
    rolled_back_right = db_session.get(Entity, right.id)
    assert rolled_back_right is not None
    assert rolled_back_right.archived_at is None


def test_revision_lifecycle_api_guards(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    left, right, run = _seed_two_org_resolution_run(
        admin_client,
        db_session,
        project,
        left_name="Hopper Computing Society",
        right_name="The Hopper Society",
        ror_raw_value="https://ror.org/05gq02987",
    )
    revision_id = run["metadata_json"]["graph_revision_id"]
    assert revision_id is not None

    activated = admin_client.post(f"/api/admin/entity-graph-revisions/{revision_id}/activate")
    assert activated.status_code == 200, activated.text
    first_activated_at = activated.json()["activated_at"]
    assert activated.json()["deactivated_at"] is None

    # Re-activating a fresh active revision is an idempotent no-op.
    again = admin_client.post(f"/api/admin/entity-graph-revisions/{revision_id}/activate")
    assert again.status_code == 200, again.text
    assert again.json()["activated_at"] == first_activated_at

    revisions = admin_client.get(
        "/api/admin/entity-graph-revisions",
        params={"project_id": str(project.id)},
    )
    assert revisions.status_code == 200, revisions.text
    revisions_by_source = {row["source_kind"]: row for row in revisions.json()}
    baseline_id = revisions_by_source["baseline"]["id"]

    rolled_back = admin_client.post(f"/api/admin/entity-graph-revisions/{baseline_id}/rollback-to")
    assert rolled_back.status_code == 200, rolled_back.text

    # The superseded revision now reports its deactivation instant.
    revisions = admin_client.get(
        "/api/admin/entity-graph-revisions",
        params={"project_id": str(project.id)},
    )
    superseded = {row["id"]: row for row in revisions.json()}[revision_id]
    assert superseded["status"] == "inactive"
    assert superseded["deactivated_at"] is not None

    # Revoked hard-identifier evidence blocks re-activation with a conflict.
    db_session.expire_all()
    claims = (
        db_session.query(EntityIdentifierClaim)
        .filter(EntityIdentifierClaim.entity_id.in_([left.id, right.id]))
        .all()
    )
    for claim in claims:
        claim.revoked_at = claim.updated_at
        db_session.add(claim)
    db_session.commit()
    conflicted = admin_client.post(f"/api/admin/entity-graph-revisions/{revision_id}/activate")
    assert conflicted.status_code == 409, conflicted.text
    assert "revoked hard-identifier evidence" in conflicted.json()["detail"]
