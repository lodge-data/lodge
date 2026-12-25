import pytest
from sqlalchemy import func, text
from sqlmodel import Session, col, select

import backend.modules.ontology.semantic_fact_lift.projector as semantic_fact_lift_projector
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.relationship_contributions.cleanup import (
    create_relationship_contribution_active_key_table,
    drop_relationship_contribution_active_key_table,
    stage_relationship_contribution_active_keys,
)
from backend.modules.ontology.resolution.decisions import reject_decision
from backend.modules.ontology.semantic_fact_lift.store import preload_relationship_cache
from backend.modules.ontology.stress_fixture import (
    DERIVED_MENTION,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    run_and_activate_resolution,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests", "acting_admin")

STRESS_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": True,
    "fail_on_candidate_truncation": True,
    "max_duplicate_block_size": 2,
    "max_oversized_blocks": 0,
}


def test_relationship_contribution_active_key_staging_dedupes_keys(
    db_session: Session,
) -> None:
    table_name = create_relationship_contribution_active_key_table(db_session)
    try:
        staged = stage_relationship_contribution_active_keys(
            db_session,
            table_name=table_name,
            contribution_keys=["alpha", "beta", "alpha", "", "gamma"],
        )
        rows = db_session.execute(
            text(f"SELECT contribution_key FROM {table_name} ORDER BY contribution_key")
        ).all()
    finally:
        drop_relationship_contribution_active_key_table(db_session, table_name=table_name)

    assert staged == 4
    assert [row.contribution_key for row in rows] == ["alpha", "beta", "gamma"]


def test_semantic_relationship_cache_preloads_existing_edge(
    db_session: Session,
    project: Project,
) -> None:
    author = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=STRESS_AUTHOR,
        canonical_name="Existing Author",
    )
    publication = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=STRESS_PUBLICATION,
        canonical_name="Existing Publication",
    )
    db_session.add(author)
    db_session.add(publication)
    db_session.flush()
    relationship = EntityRelationship(
        project_id=project.id,
        tenant_id=project.tenant_id,
        from_entity_id=author.id,
        to_entity_id=publication.id,
        relationship_type="stress_semantic_authored",
        properties={"source": "existing"},
    )
    db_session.add(relationship)
    db_session.flush()

    relationship_cache = {}
    preload_relationship_cache(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        relationship_keys={
            (author.id, publication.id, "stress_semantic_authored"),
        },
        relationship_cache=relationship_cache,
    )

    assert (
        relationship_cache[(author.id, publication.id, "stress_semantic_authored")].id
        == relationship.id
    )


def test_stress_fixture_writes_source_backed_contract_ready_rows(
    db_session: Session,
    project: Project,
) -> None:
    payload = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-small",
            author_groups=12,
            author_duplicates=2,
            publication_groups=3,
            publication_duplicates=2,
            institution_groups=2,
            institution_duplicates=2,
            relationships=5,
            derived_mentions=4,
            same_name_author_groups=12,
            publication_conflict_groups=1,
        ),
    )

    assert payload["counts"] == {
        "entities": 38,
        "entity_contributions": 38,
        "identifier_claims": 40,
        "relationships": 19,
        "relationship_contributions": 19,
    }
    assert set(payload["sql_stage_timings_sec"]) >= {
        "stage_relationships",
        "insert_relationships",
        "insert_relationship_contributions",
        "fixture_counts",
    }
    assert all(value >= 0 for value in payload["sql_stage_timings_sec"].values())
    assert payload["contracts"][STRESS_AUTHOR]["hard_identifier_namespaces"] == ["orcid"]
    assert payload["contracts"][STRESS_AUTHOR]["activation_gate_config"] == (
        STRESS_ACTIVATION_GATE_CONFIG
    )
    assert payload["contracts"][STRESS_PUBLICATION]["hard_identifier_namespaces"] == [
        "doi",
        "pmid",
    ]
    assert payload["contracts"][STRESS_PUBLICATION]["activation_gate_config"] == (
        STRESS_ACTIVATION_GATE_CONFIG
    )
    assert payload["contracts"][STRESS_INSTITUTION]["activation_gate_config"] == (
        STRESS_ACTIVATION_GATE_CONFIG
    )
    assert payload["contracts"][DERIVED_MENTION]["strategy"] == "disabled"
    assert payload["contracts"][DERIVED_MENTION]["activation_gate_config"] == {}
    assert payload["contracts"][STRESS_AUTHORSHIP_FACT]["activation_gate_config"] == {}
    relationship_contribution = db_session.exec(
        select(OntologyRelationshipContribution)
        .where(col(OntologyRelationshipContribution.project_id) == project.id)
        .where(col(OntologyRelationshipContribution.write_scope) == "unit-small")
        .limit(1)
    ).one()
    assert relationship_contribution.source_locator is None
    assert relationship_contribution.output_locator is None
    assert relationship_contribution.evidence_locator
    assert relationship_contribution.evidence_locator["kind"] in {
        "affiliation",
        "authored",
        "derived_mention",
        "publication_institution",
    }
    relationship = db_session.exec(
        select(EntityRelationship)
        .where(col(EntityRelationship.project_id) == project.id)
        .where(col(EntityRelationship.write_scope) == "unit-small")
        .limit(1)
    ).one()
    assert relationship.output_locator is None

    active_authors = _active_entity_count(db_session, project, STRESS_AUTHOR)
    shared_name_count = db_session.exec(
        select(func.count(col(Entity.id))).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == STRESS_AUTHOR,
            col(Entity.canonical_name) == "Shared Researcher 0",
            col(Entity.archived_at).is_(None),
        )
    ).one()
    assert active_authors == 24
    assert int(shared_name_count or 0) == 4
    try:
        create_ontology_stress_fixture(
            db_session,
            config=OntologyStressFixtureConfig(
                project_id=project.id,
                batch_tag="unit-small",
                author_groups=1,
                publication_groups=1,
                institution_groups=1,
            ),
        )
    except ValueError as exc:
        assert "already exists" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("duplicate batch tag should fail closed")

    second_payload = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-small-second",
            author_groups=1,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
        ),
    )
    assert second_payload["counts"]["entities"] == 6


def test_stress_fixture_exercises_resolution_revision_and_network_projection(
    db_session: Session,
    project: Project,
) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-e2e",
            author_groups=3,
            author_duplicates=2,
            publication_groups=2,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=4,
            derived_mentions=2,
            same_name_author_groups=0,
            publication_conflict_groups=1,
        ),
    )

    run_payloads = {
        entity_type: run_and_activate_resolution(db_session, project, entity_type)
        for entity_type in (STRESS_AUTHOR, STRESS_PUBLICATION, STRESS_INSTITUTION)
    }
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    audit = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert run_payloads[STRESS_AUTHOR]["auto_merge"] == 3
    assert run_payloads[STRESS_AUTHOR]["activation_gate_status"] == "pass"
    assert run_payloads[STRESS_PUBLICATION]["auto_merge"] == 1
    assert run_payloads[STRESS_PUBLICATION]["cannot_link"] == 1
    assert run_payloads[STRESS_PUBLICATION]["activation_gate_status"] == "pass"
    assert run_payloads[STRESS_INSTITUTION]["auto_merge"] == 1
    assert run_payloads[STRESS_INSTITUTION]["activation_gate_status"] == "pass"
    assert _active_entity_count(db_session, project, STRESS_AUTHOR) == 3
    assert _active_entity_count(db_session, project, STRESS_PUBLICATION) == 3
    assert _active_entity_count(db_session, project, STRESS_INSTITUTION) == 1
    assert projection.node_count == 7
    assert projection.edge_count == 12
    assert projection.metadata_json["active_entity_graph_revision_id"] == str(
        project.active_entity_graph_revision_id
    )
    # The automated conflict result can be reconsidered by a future contract.
    # Closeout requires the fixture reviewer to confirm the distinct pair.
    assert audit["gate_status"] == "fail"
    errors = [finding for finding in audit["findings"] if finding["severity"] == "error"]
    assert [finding["code"] for finding in errors] == ["actionable_duplicate_identifier_blocks"]
    decision = db_session.exec(
        select(EntityResolutionDecision).where(
            EntityResolutionDecision.project_id == project.id,
            EntityResolutionDecision.tenant_id == project.tenant_id,
            EntityResolutionDecision.entity_type_name == STRESS_PUBLICATION,
            EntityResolutionDecision.status == "rejected",
        )
    ).one()
    assert decision.protected is False
    reject_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        note="Fixture reviewer confirms the publications describe distinct works.",
    )
    assert decision.protected is True
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    audit = collect_ontology_e2e_path_audit(db_session, project_id=project.id, read_only=False)
    assert audit["gate_status"] == "pass"
    assert [finding for finding in audit["findings"] if finding["severity"] == "error"] == []
    assert audit["relationships"]["integrity"]["raw_archived_endpoint_edges"] > 0
    assert audit["relationships"]["integrity"]["archived_endpoint_edges"] == 0


def test_stress_fixture_exercises_source_defined_semantic_fact_lift_path(
    db_session: Session,
    project: Project,
) -> None:
    payload = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-semantic-fact-lift",
            author_groups=4,
            author_duplicates=2,
            publication_groups=4,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=1,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            publication_conflict_groups=0,
            semantic_fact_lift_rows=4,
        ),
    )

    semantic_payload = payload["semantic_fact_lift"]
    assert semantic_payload["enabled"] is True
    assert semantic_payload["fact_rows"] == 4
    assert semantic_payload["materialization_runs"]["authors"]["entity_count"] == 4
    assert semantic_payload["materialization_runs"]["publications"]["entity_count"] == 4
    assert semantic_payload["materialization_runs"]["facts"]["relationship_count"] == 12
    assert set(semantic_payload["materialization_runs"]["facts"]["stage_timings_sec"]) >= {
        "read_rows",
        "materialize_rows",
        "persist_row_inserts",
        "persist_row_inserts.entity_tabular_contribution_values",
        "persist_row_inserts.relationship_contribution_values",
        "persist_row_inserts.relationship_insert_values",
        "relationship_read_model_maintenance",
        "semantic_fact_lift",
        "total_before_completion",
    }
    assert (
        "property_provenance_write"
        not in semantic_payload["materialization_runs"]["facts"]["stage_timings_sec"]
    )
    semantic_summary = semantic_payload["materialization_runs"]["facts"][
        "semantic_fact_lift_summary"
    ]
    assert semantic_summary["relationships"] == 4
    assert semantic_summary["candidates"] == 4
    assert semantic_summary["active_keys"] == 4
    assert set(semantic_summary["stage_timings_sec"]) >= {
        "load_fact_entities",
        "load_role_endpoints",
        "build_candidates",
        "load_existing_contributions",
        "load_endpoint_tenant_ids",
        "preload_relationship_cache",
        "apply_candidates",
        "persist_outputs",
        "stage_active_keys",
        "delete_stale_outputs",
    }
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.project_id) == project.id)
        )
        == 0
    )
    assert semantic_payload["relationship_contributions"] == {
        "tabular_relationship_join": 8,
        "semantic_fact_lift": 4,
    }

    for entity_type in (STRESS_AUTHOR, STRESS_PUBLICATION, STRESS_INSTITUTION):
        run_and_activate_resolution(db_session, project, entity_type)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    audit = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert _active_entity_count(db_session, project, STRESS_AUTHOR) == 4
    assert _active_entity_count(db_session, project, STRESS_PUBLICATION) == 4
    assert _active_entity_count(db_session, project, STRESS_AUTHORSHIP_FACT) == 4
    assert projection.metadata_json["active_entity_graph_revision_id"] == str(
        project.active_entity_graph_revision_id
    )
    semantic_audit = audit["semantic_relationship_projection"]
    configured = semantic_audit["configured_semantic_fact_lifts"]
    assert configured[0]["fact_entity_type"] == STRESS_AUTHORSHIP_FACT
    assert configured[0]["semantic_fact_lifts"] == 1
    assert semantic_audit["configured_semantic_fact_lifts_without_outputs"] == []
    assert {
        row["projector_key"] for row in semantic_audit["non_llm_relationship_contributions"]
    } >= {"tabular_relationship_join", "semantic_fact_lift_projection"}
    assert semantic_audit["semantic_fact_lift_contributions"][0]["contributions"] == 4
    assert [finding for finding in audit["findings"] if finding["severity"] == "error"] == []


def test_semantic_fact_lift_reuses_created_edges_across_chunks(
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    monkeypatch.setattr(semantic_fact_lift_projector, "CHUNK_SIZE", 2)

    payload = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-semantic-duplicate-edge",
            author_groups=1,
            author_duplicates=1,
            publication_groups=1,
            publication_duplicates=1,
            institution_groups=1,
            institution_duplicates=1,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            publication_conflict_groups=0,
            semantic_fact_lift_rows=4,
        ),
    )

    semantic_summary = payload["semantic_fact_lift"]["materialization_runs"]["facts"][
        "semantic_fact_lift_summary"
    ]
    assert semantic_summary["relationships"] == 4
    assert semantic_summary["created_relationships"] == 1
    assert semantic_summary["inserted_contributions"] == 4

    semantic_edges = db_session.scalar(
        select(func.count())
        .select_from(EntityRelationship)
        .where(col(EntityRelationship.project_id) == project.id)
        .where(col(EntityRelationship.relationship_type) == "stress_semantic_authored")
    )
    semantic_contributions = db_session.scalar(
        select(func.count())
        .select_from(OntologyRelationshipContribution)
        .where(col(OntologyRelationshipContribution.project_id) == project.id)
        .where(
            col(OntologyRelationshipContribution.relationship_type) == "stress_semantic_authored"
        )
    )
    assert semantic_edges == 1
    assert semantic_contributions == 4


def _active_entity_count(session: Session, project: Project, entity_type: str) -> int:
    row = session.execute(
        text(
            """
            SELECT count(*)::bigint AS entity_count
            FROM entities
            WHERE project_id = :project_id
              AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
              AND entity_type = :entity_type
              AND archived_at IS NULL
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "entity_type": entity_type,
        },
    ).one()
    return int(row.entity_count or 0)
