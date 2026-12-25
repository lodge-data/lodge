import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
import backend.scripts.ontology.ontology_resolution_scale_harness as scale_harness
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.scripts.ontology.ontology_resolution_scale_harness import collect_resolution_scale_harness

_TEST_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


def test_contract_validation_rejects_row_fact_shared_identifier_merges() -> None:
    with pytest.raises(ir.InvalidResolutionContractError, match="row/fact entity type"):
        ir.validate_resolution_contract(
            entity_type_name="clinical_trial_site",
            hard_identifier_namespaces=["nct_id"],
            weak_identifier_namespaces=[],
            strategy="deterministic_only",
            activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
        )

    with pytest.raises(ir.InvalidResolutionContractError, match="disabled contracts"):
        ir.validate_resolution_contract(
            entity_type_name="clinical_trial_site",
            hard_identifier_namespaces=["nct_id"],
            weak_identifier_namespaces=[],
            strategy="disabled",
        )


def test_default_contract_disables_row_fact_entity_types(
    db_session: Session,
    project: Project,
) -> None:
    for entity_type in ("clinical_trial_site", "regulatory_submission"):
        contract = ir.ensure_resolution_contract(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )

        assert contract.strategy == "disabled"
        assert contract.hard_identifier_namespaces == []
        assert contract.weak_identifier_namespaces == []
        assert contract.splink_blocking_config == {}
        assert contract.splink_comparison_config == {}


def test_run_revalidates_persisted_row_fact_contracts(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial_site",
        canonical_name="Site row",
        aliases=[],
        properties={"nct_id": "NCT01234567"},
        mention_count=1,
    )
    bad_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial_site",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([entity, bad_contract])
    db_session.commit()

    with pytest.raises(ir.InvalidResolutionContractError, match="row/fact entity type"):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=bad_contract.id,
        )

    run_count = db_session.exec(select(func.count(col(EntityResolutionRun.id)))).one()
    assert int(run_count or 0) == 0


def test_row_fact_resolution_requires_source_defined_composite_key() -> None:
    with pytest.raises(ir.InvalidResolutionContractError, match="entity-unique composite key"):
        ir.validate_resolution_contract(
            entity_type_name="regulatory_submission",
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
            identifier_role_config={
                "fda_application_number": {"role": "grouping_key"},
            },
            composite_key_config={},
            strategy="deterministic_only",
            activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
        )


def test_source_defined_composite_key_merges_only_exact_row_duplicates(
    db_session: Session,
    project: Project,
) -> None:
    first = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name="BLA125469 supplement 7",
        aliases=[],
        properties={"fda_application_number": "BLA125469", "submission_number": "7"},
        mention_count=3,
    )
    duplicate = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name="BLA 125469 SUPPL 7",
        aliases=[],
        properties={"fda_application_number": "bla 125469", "submission_number": "7"},
        mention_count=1,
    )
    sibling = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name="BLA125469 supplement 8",
        aliases=[],
        properties={"fda_application_number": "BLA125469", "submission_number": "8"},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="regulatory_submission",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        identifier_role_config={
            "namespaces": [
                {"namespace": "fda_application_number", "role": "grouping_key"},
            ]
        },
        composite_key_config={
            "keys": [
                {
                    "name": "source_submission_key",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "identifier", "namespace": "fda_application_number"},
                        {"kind": "property", "path": "submission_number"},
                    ],
                    "source": {"definition": "test mapping"},
                }
            ]
        },
    )
    namespace = next(
        row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if row.name == "fda_application_number"
    )
    db_session.add_all([first, duplicate, sibling, contract])
    db_session.flush()
    db_session.add_all(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="regulatory_submission",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value=entity.properties["fda_application_number"],
            normalized_value="BLA125469",
            validation_status="valid",
        )
        for entity in (first, duplicate, sibling)
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["candidate_pairs_considered"] == 1
    assert [candidate.source_kind for candidate in result.candidates] == ["composite_key"]
    assert result.candidates[0].evidence["composite_key"] == "source_submission_key"
    assert set(result.candidates[0].evidence["values"]) == {"BLA125469", "7"}
    assert sibling.id not in {
        result.candidates[0].source_entity_id,
        result.candidates[0].candidate_entity_id,
    }


def test_resolution_scale_harness_reports_invalid_row_fact_contract(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial_site",
        canonical_name="Site row",
        aliases=[],
        properties={"nct_id": "NCT01234567"},
        mention_count=1,
    )
    bad_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial_site",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([entity, bad_contract])
    db_session.commit()

    payload = collect_resolution_scale_harness(
        db_session,
        project_id=project.id,
        entity_types=["clinical_trial_site"],
    )

    assert payload["gate_status"] == "fail"
    assert payload["entity_types"][0]["status"] == "invalid_contract"
    assert "row/fact entity type" in payload["entity_types"][0]["contract_validation_error"]
    run_count = db_session.exec(select(func.count(col(EntityResolutionRun.id)))).one()
    assert int(run_count or 0) == 0


def test_resolution_scale_harness_reports_activation_gate_blocks(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="regulatory_submission",
                canonical_name=f"BLA125469 duplicate {index}",
                aliases=[],
                properties={"application_number": "BLA125469", "submission_number": "7"},
                mention_count=1,
            )
            for index in range(3)
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="regulatory_submission",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        composite_key_config={
            "keys": [
                {
                    "name": "source_application_key",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "property", "path": ["application_number"]},
                        {"kind": "property", "path": ["submission_number"]},
                    ],
                }
            ]
        },
        activation_gate_config={"max_duplicate_block_size": 2},
    )
    db_session.add(contract)
    db_session.commit()

    payload = collect_resolution_scale_harness(
        db_session,
        project_id=project.id,
        entity_types=["regulatory_submission"],
        sync_source_defined_contracts=False,
    )

    assert payload["gate_status"] == "fail"
    row = payload["entity_types"][0]
    assert row["run"]["activation_gate"]["blocked"] is True
    assert row["run"]["counts"]["candidates_stored"] == 0
    assert row["run"]["counts"]["decisions_written"] == 0
    assert row["run"]["candidate_source_kind_counts"] == {"composite_key": 2}
    assert "activation gate blocked graph-changing run" in row["gate_failures"][0]
    assert row["contract"]["activation_gate_config"] == {"max_duplicate_block_size": 2}


def test_resolution_scale_harness_captures_noisy_engine_output(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Publication row",
        aliases=[],
        properties={"doi": "10.1000/noisy"},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.commit()

    def noisy_run(*args: object, **kwargs: object) -> SimpleNamespace:
        print("splink warning on stdout")
        return SimpleNamespace(
            run=SimpleNamespace(
                id=uuid.uuid4(),
                status="completed",
                counts={},
                metadata_json={},
            ),
            candidates=[],
            graph_revision=None,
        )

    monkeypatch.setattr(scale_harness, "run_contract_resolution", noisy_run)

    payload = collect_resolution_scale_harness(
        db_session,
        project_id=project.id,
        entity_types=["publication"],
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert payload["gate_status"] == "pass"
    assert payload["entity_types"][0]["contract"]["resolution_profile"] == (
        ir.RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC
    )
    run_payload = payload["entity_types"][0]["run"]
    assert run_payload["captured_output_line_count"] == 1
    assert run_payload["captured_output_sample"] == ["stdout: splink warning on stdout"]


def test_resolution_scale_harness_scopes_source_contract_sync(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name="Publication row",
            aliases=[],
            properties={},
            mention_count=1,
        )
    )
    db_session.commit()
    calls: list[str | None] = []

    def fake_sync(*args: object, **kwargs: object) -> list[EntityResolutionContract]:
        calls.append(kwargs.get("entity_type_name"))
        return []

    monkeypatch.setattr(
        scale_harness,
        "ensure_source_defined_resolution_contracts_for_project",
        fake_sync,
    )

    payload = collect_resolution_scale_harness(
        db_session,
        project_id=project.id,
        entity_types=["publication"],
        audit_only=True,
    )

    assert payload["gate_status"] == "pass"
    assert calls == ["publication"]


def test_revision_compile_collapses_transitive_hard_id_components(
    db_session: Session,
    project: Project,
) -> None:
    doi_keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="DOI keeper",
        aliases=[],
        properties={"doi": "10.1000/shared"},
        mention_count=3,
    )
    bridge = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Bridge publication",
        aliases=[],
        properties={"doi": "10.1000/shared", "pmid": "12345"},
        mention_count=1,
    )
    component_keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Component keeper",
        aliases=[],
        properties={"pmid": "12345"},
        mention_count=5,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
        hard_identifier_namespaces=["doi", "pmid"],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([doi_keeper, bridge, component_keeper, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.run.counts["auto_merge"] == 2
    assert result.graph_revision is not None
    memberships = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == result.graph_revision.id
        )
    ).all()
    assert len(memberships) == 2
    by_member = {row.member_entity_id: row for row in memberships}
    assert by_member[doi_keeper.id].canonical_entity_id == component_keeper.id
    assert by_member[bridge.id].canonical_entity_id == component_keeper.id
    assert component_keeper.id not in by_member
    assert result.graph_revision.metadata_json["membership_count"] == 3
