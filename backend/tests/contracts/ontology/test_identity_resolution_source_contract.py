import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


@pytest.mark.parametrize(
    "namespace,column",
    [
        ("state_license_number", "license_number"),
        ("fda_recall_number", "recall_number"),
        ("epa_frs_id", "registry_id"),
        ("fsis_establishment_number", "establishment_number"),
    ],
)
def test_food_regulatory_namespaces_compile_as_entity_unique(
    namespace: str,
    column: str,
) -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "food_facility",
            "identity_columns": [column],
            "identity_resolution": {
                "identifier_claims": [
                    {"namespace": namespace, "column": column, "role": "entity_unique"}
                ]
            },
        }
    )

    assert compiled is not None
    assert compiled.identifier_role_config == {
        "namespaces": [{"namespace": namespace, "role": "entity_unique"}]
    }


def test_implicit_identity_columns_only_trust_registered_namespaces() -> None:
    registered = ir.compile_tabular_source_identity_contract(
        mapping_config={"entity_type": "publication", "identity_columns": ["doi"]}
    )
    source_local = ir.compile_tabular_source_identity_contract(
        mapping_config={"entity_type": "publication", "identity_columns": ["condition"]}
    )

    assert registered is not None
    assert registered.identifier_role_config == {
        "namespaces": [{"namespace": "doi", "role": "entity_unique"}]
    }
    assert source_local is not None
    assert source_local.identifier_role_config == {}
    assert source_local.composite_key_config["keys"][0]["scope"] == "source_asset"


def test_source_defined_mapping_compiles_identity_contract_from_columns() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "regulatory_submission",
            "identity_columns": ["application_number", "submission_number", "document_key"],
            "property_mappings": [{"property": "status", "column": "submission_status"}],
            "identity_resolution": {
                "identifier_claims": [
                    {
                        "namespace": "fda_application_number",
                        "column": "application_number",
                        "role": "grouping_key",
                    }
                ],
                "composite_from_identity_columns": True,
            },
        }
    )

    assert compiled is not None
    assert compiled.strategy == "deterministic_only"
    assert compiled.hard_identifier_namespaces == []
    assert compiled.weak_identifier_namespaces == []
    assert compiled.identifier_role_config == {
        "namespaces": [{"namespace": "fda_application_number", "role": "grouping_key"}]
    }
    key = compiled.composite_key_config["keys"][0]
    assert key["name"] == "source_identity"
    assert key["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "identifier", "namespace": "fda_application_number"},
        {"kind": "property", "path": ["_tabular", "identity", "submission_number"]},
        {"kind": "property", "path": ["_tabular", "identity", "document_key"]},
    ]
    assert compiled.activation_gate_config["fail_on_candidate_truncation"] is True
    assert compiled.activation_gate_config["max_divergent_composite_key_blocks"] == 0
    assert compiled.activation_gate_config["max_divergent_duplicate_block_size"] == 25


def test_source_defined_weak_only_claims_compile_as_qa_sample() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "author",
            "identity_columns": ["author_id"],
            "identity_resolution": {
                "identifier_claims": [
                    {
                        "namespace": "openalex_author_id",
                        "column": "author_id",
                        "role": "weak_signal",
                    }
                ]
            },
        }
    )

    assert compiled is not None
    assert compiled.strategy == "qa_sample"
    assert compiled.hard_identifier_namespaces == []
    assert compiled.weak_identifier_namespaces == []
    assert compiled.identifier_role_config == {
        "namespaces": [{"namespace": "openalex_author_id", "role": "weak_signal"}]
    }
    assert ir.entity_unique_identifier_namespaces(compiled) == set()
    assert ir.weak_signal_identifier_namespaces(compiled) == {"openalex_author_id"}


def test_source_defined_weak_claim_preserves_source_asset_conflict_scope() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "food_facility",
            "identity_columns": ["license_number"],
            "identity_resolution": {
                "identifier_claims": [
                    {
                        "namespace": "state_license_number",
                        "column": "license_number",
                        "role": "weak_signal",
                        "conflict_scope": "source_asset",
                    }
                ]
            },
        }
    )

    assert compiled is not None
    assert compiled.identifier_role_config == {
        "namespaces": [
            {
                "namespace": "state_license_number",
                "role": "weak_signal",
                "conflict_scope": "source_asset",
            }
        ]
    }


def test_source_defined_contract_replaces_disabled_row_fact_default(
    db_session: Session,
    project: Project,
) -> None:
    disabled = ir.ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="regulatory_submission",
    )
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="regulatory_submission",
        identity_columns=["application_number", "submission_number"],
    )

    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.refresh(disabled)

    assert contract is not None
    assert table.id == mapping.datatable_id
    assert disabled.enabled is False
    assert contract.version == disabled.version + 1
    assert contract.strategy == "deterministic_only"
    assert contract.metadata_json["source_defined"] is True
    assert contract.activation_gate_config["source_definition_required"] is True
    assert contract.composite_key_config["keys"][0]["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "property", "path": ["_tabular", "identity", "application_number"]},
        {"kind": "property", "path": ["_tabular", "identity", "submission_number"]},
    ]


def test_source_defined_contract_replaces_stale_hard_identifier_roles(
    db_session: Session,
    project: Project,
) -> None:
    current = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi", "pmid"],
        weak_identifier_namespaces=[],
        metadata_json={"source_defined": True, "source_definition_kind": "tabular_mapping"},
    )
    db_session.add(current)
    _table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
        identity_resolution={
            "identifier_claims": [{"namespace": "doi", "column": "doi", "role": "entity_unique"}]
        },
    )

    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )

    assert contract is not None
    assert contract.version == 2
    assert contract.identifier_role_config == {
        "namespaces": [{"namespace": "doi", "role": "entity_unique"}]
    }
    assert ir.entity_unique_identifier_namespaces(contract) == {"doi"}


def test_source_defined_contract_preserves_existing_non_tabular_hard_policy(
    db_session: Session,
    project: Project,
) -> None:
    current = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi", "pmid"],
        weak_identifier_namespaces=[],
        metadata_json={"source_defined": True, "stress_fixture": True},
    )
    db_session.add(current)
    _table, mapping = source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
        identity_resolution={
            "identifier_claims": [{"namespace": "doi", "column": "doi", "role": "entity_unique"}]
        },
    )

    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.refresh(current)

    assert contract is not None
    assert current.enabled is False
    assert contract.version == 2
    assert contract.hard_identifier_namespaces == ["doi", "pmid"]
    assert contract.identifier_role_config == {
        "namespaces": [{"namespace": "doi", "role": "entity_unique"}]
    }
    assert ir.entity_unique_identifier_namespaces(contract) == {"doi", "pmid"}
    assert contract.metadata_json["preserved_namespace_policy_from_contract_id"] == str(current.id)

    rebuilt = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )

    assert rebuilt is not None
    assert rebuilt.id == contract.id
    assert rebuilt.hard_identifier_namespaces == ["doi", "pmid"]
    assert ir.entity_unique_identifier_namespaces(rebuilt) == {"doi", "pmid"}


def test_source_defined_contract_rebuild_downgrades_corrected_source_role(
    db_session: Session,
    project: Project,
) -> None:
    stale = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        identifier_role_config={
            "namespaces": [
                {"namespace": "openalex_author_id", "role": "entity_unique"},
                {"namespace": "orcid", "role": "entity_unique"},
            ]
        },
        metadata_json={"source_defined": True},
    )
    db_session.add(stale)
    _table, mapping = source_mapping(
        db_session,
        project,
        entity_type="author",
        identity_columns=["author_id", "orcid"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_author_id",
                    "column": "author_id",
                    "role": "weak_signal",
                },
                {"namespace": "orcid", "column": "orcid", "role": "entity_unique"},
            ]
        },
    )

    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )

    assert contract is not None
    assert contract.version == 2
    assert ir.entity_unique_identifier_namespaces(contract) == {"orcid"}
    assert ir.weak_signal_identifier_namespaces(contract) == {"openalex_author_id"}


def test_source_sync_preserves_operator_resolution_policy(
    db_session: Session,
    project: Project,
) -> None:
    """An operator-upgraded contract must survive re-materialization syncs.

    The source definition owns identity fields only; strategy, blocking, and
    review flow belong to the operator. Before this held, every materialize
    minted a fresh deterministic version that silently outranked the judge
    contract the operator had configured.
    """
    _table, mapping = source_mapping(
        db_session,
        project,
        entity_type="athlete",
        identity_columns=["athlete_key"],
    )
    first = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert first is not None
    assert first.strategy == "deterministic_only"

    blocking = {
        "rules": [{"kind": "canonical_name_normalized"}, {"kind": "embedding_ann"}]
    }
    upgraded = supersede_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="athlete",
        current=first,
        strategy="probabilistic_auto",
        review_mode="llm",
        splink_blocking_config=blocking,
    )
    db_session.commit()

    # Re-sync with an unchanged source definition: the operator contract is
    # the match, no new version is minted.
    resynced = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert resynced is not None
    assert resynced.id == upgraded.id
    assert resynced.strategy == "probabilistic_auto"

    # A genuine identity change still supersedes -- but carries the
    # operator's policy instead of resetting it to compiled defaults.
    cfg = dict(mapping.mapping_config)
    cfg["identity_columns"] = ["athlete_key", "school_host"]
    mapping.mapping_config = cfg
    db_session.add(mapping)
    db_session.commit()

    rebuilt = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert rebuilt is not None
    assert rebuilt.id != upgraded.id
    assert rebuilt.version == upgraded.version + 1
    assert rebuilt.strategy == "probabilistic_auto"
    assert rebuilt.review_mode == "llm"
    assert rebuilt.splink_blocking_config == blocking
    assert (
        rebuilt.cluster_validation_policy["require_no_hard_identifier_conflicts"] is True
    )


def test_source_sync_preserves_operator_metadata_knobs_and_disable(
    db_session: Session,
    project: Project,
) -> None:
    """Operator metadata policy (application_policy) and a deliberate,
    operator-authored strategy="disabled" both survive a source resync."""
    _table, mapping = source_mapping(
        db_session,
        project,
        entity_type="coach",
        identity_columns=["coach_key"],
    )
    first = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert first is not None

    authored = supersede_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="coach",
        current=first,
        strategy="disabled",
        activation_gate_config={},
        metadata_json={
            **{k: v for k, v in (first.metadata_json or {}).items()},
            "application_policy": {"mode": "review_all"},
        },
    )
    db_session.commit()

    # identity change forces a supersede; the operator's disable and their
    # metadata knob must both come through
    cfg = dict(mapping.mapping_config)
    cfg["identity_columns"] = ["coach_key", "school_host"]
    mapping.mapping_config = cfg
    db_session.add(mapping)
    db_session.commit()

    rebuilt = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    assert rebuilt is not None
    assert rebuilt.id != authored.id
    assert rebuilt.strategy == "disabled"
    assert rebuilt.metadata_json["application_policy"] == {"mode": "review_all"}
