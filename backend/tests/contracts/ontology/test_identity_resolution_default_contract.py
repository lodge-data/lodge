"""Default identity-resolution contract coverage."""

from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project


def test_default_contract_disables_entity_types_without_hard_identifiers(
    db_session: Session,
    project: Project,
) -> None:
    contract = ir.ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="theme",
    )

    assert contract.strategy == "disabled"
    assert contract.hard_identifier_namespaces == []
    assert contract.weak_identifier_namespaces == []
    assert contract.splink_blocking_config == {}
    assert contract.splink_comparison_config == {}


def test_default_contract_sync_covers_active_document_entity_types(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="theme",
                canonical_name="type 2 diabetes",
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="organization",
                canonical_name="Novo Nordisk",
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="person",
                canonical_name="Darrow Lunt",
            ),
        ]
    )
    db_session.commit()

    contracts = ir.ensure_default_resolution_contracts_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    by_type = {contract.entity_type_name: contract for contract in contracts}
    assert by_type["theme"].strategy == "disabled"
    assert by_type["organization"].hard_identifier_namespaces == ["ror_id", "wikidata_qid"]
    assert by_type["person"].strategy == "deterministic_only"
    assert by_type["person"].hard_identifier_namespaces == ["orcid"]


def test_ensure_resolution_contract_never_drops_embedding_ann_champion(
    db_session: Session,
    project: Project,
) -> None:
    """A configured probabilistic_auto + embedding_ann contract (the encoder/
    reranker champion lane) must NEVER be reverted to the type's weaker default
    (person defaults to deterministic_only). Previously the default-refresh
    disabled it and recreated a bare default every run, silently dropping the
    encoder."""

    champion = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=["orcid"],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "blocking_rules": ["canonical_name_normalized", "weak_identifier", "embedding_ann"],
            "embedding_model_version": "encoder-v2",
            "embedding_max_distance": 0.5,
            "embedding_top_k": 100,
            "max_block_size": 200,
            "max_candidate_pairs": 500_000,
        },
        activation_gate_config={"enabled": True},
        metadata_json={"default_contract": True},
    )
    db_session.add(champion)
    db_session.commit()

    result = ir.ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
    )

    assert result.id == champion.id  # same contract, not a reverted default
    assert result.strategy == "probabilistic_auto"
    assert "embedding_ann" in result.splink_blocking_config["blocking_rules"]
    assert result.enabled is True
