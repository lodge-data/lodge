import backend.modules.ontology.identity_resolution as ir


def test_extracts_embedded_orcid_claim_from_source_mapped_author_name() -> None:
    claims = ir.extract_identifier_claims_from_properties(
        entity_type_name="author",
        properties={
            "_tabular": {
                "identity": {
                    "author_name": "Hill, Lisa J; id_orcid 0000-0001-8431-7029",
                },
            },
        },
    )

    assert [(claim.namespace_name, claim.normalized_value) for claim in claims] == [
        ("orcid", "0000-0001-8431-7029")
    ]
    assert claims[0].source == "entity.properties.embedded_identifier"
    assert claims[0].source_path == "_tabular.identity.author_name"


def test_embedded_claim_extraction_respects_entity_type_namespace_policy() -> None:
    claims = ir.extract_identifier_claims_from_properties(
        entity_type_name="author",
        properties={
            "notes": "related work_id W123456789 and nct_id NCT01234567",
        },
    )

    assert claims == []


def test_property_claim_extraction_respects_entity_type_namespace_policy() -> None:
    claims = ir.extract_identifier_claims_from_properties(
        entity_type_name="author",
        properties={
            "_tabular": {
                "identity": {
                    "work_id": "W7112799780",
                    "openalex_author_id": "A5079095481",
                },
            },
        },
    )

    assert [(claim.namespace_name, claim.normalized_value) for claim in claims] == [
        ("openalex_author_id", "A5079095481")
    ]


def test_invalid_embedded_identifier_value_is_ignored() -> None:
    claims = ir.extract_identifier_claims_from_properties(
        entity_type_name="author",
        properties={"author_name": "Example Person; orcid not-an-orcid"},
    )

    assert claims == []
