import backend.modules.ontology.identity_resolution as ir


def test_source_defined_composite_key_overrides_disabled_strategy() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "authorship",
            "identity_columns": ["work_id", "author_id"],
            "identity_resolution": {
                "strategy": "disabled",
                "identifier_claims": [
                    {
                        "namespace": "openalex_work_id",
                        "column": "work_id",
                        "role": "composite_component",
                    },
                    {
                        "namespace": "openalex_author_id",
                        "column": "author_id",
                        "role": "composite_component",
                    },
                ],
                "composite_from_identity_columns": True,
            },
        }
    )

    assert compiled is not None
    assert compiled.strategy == "deterministic_only"
    assert compiled.metadata_json["source_declared_strategy"] == "disabled"
    assert compiled.composite_key_config["keys"][0]["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "identifier", "namespace": "openalex_work_id"},
        {"kind": "identifier", "namespace": "openalex_author_id"},
    ]


def test_source_defined_contract_infers_namespace_claims_from_identity_columns() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "clinical_trial",
            "identity_columns": ["nct_id"],
            "property_mappings": [],
        }
    )

    assert compiled is not None
    assert compiled.strategy == "deterministic_only"
    assert compiled.identifier_role_config == {
        "namespaces": [{"namespace": "nct_id", "role": "entity_unique"}]
    }
    assert compiled.composite_key_config == {}

    specs = ir.compile_tabular_identifier_claim_specs(
        {
            "entity_type": "clinical_trial",
            "identity_columns": ["nct_id"],
            "property_mappings": [],
        }
    )
    assert [(spec.namespace_name, spec.column, spec.confidence) for spec in specs] == [
        ("nct_id", "nct_id", 1.0)
    ]


def test_inferred_claim_specs_skip_row_fact_entity_types() -> None:
    specs = ir.compile_tabular_identifier_claim_specs(
        {
            "entity_type": "derived_trial_evidence_record",
            "identity_columns": ["nct_id", "row_id"],
            "property_mappings": [],
        }
    )

    assert specs == []


def test_source_defined_contract_falls_back_to_source_scoped_composite_key() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "clinical_condition",
            "identity_columns": ["condition"],
            "property_mappings": [],
        }
    )

    assert compiled is not None
    assert compiled.strategy == "deterministic_only"
    assert compiled.identifier_role_config == {}
    assert compiled.composite_key_config["keys"][0]["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "property", "path": ["_tabular", "identity", "condition"]},
    ]


def test_source_defined_contract_infers_url_claims() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "news_article",
            "identity_columns": ["url"],
            "property_mappings": [],
        }
    )

    assert compiled is not None
    assert compiled.identifier_role_config == {
        "namespaces": [{"namespace": "url", "role": "entity_unique"}]
    }
    assert compiled.hard_identifier_namespaces == []
