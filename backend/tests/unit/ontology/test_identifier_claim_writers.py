"""Which namespaces a mapping writes claims in, as identifier relationship targets read them."""

from __future__ import annotations

from backend.modules.ontology.tabular_mapping.identifiers.claim_writers import (
    mapping_claim_namespaces,
)


def teams(**extra: object) -> dict[str, object]:
    return {
        "entity_type": "team",
        "identity_columns": ["team_key"],
        "property_mappings": [{"property": "hoops_id", "column": "hoops_id", "type": "string"}],
        **extra,
    }


def test_a_claim_inferred_from_an_identity_column_is_written_but_not_unique() -> None:
    config = {"entity_type": "team", "identity_columns": ["court_metrics_team_id"]}

    assert mapping_claim_namespaces(config, unique_only=False) == {"court_metrics_team_id"}
    assert mapping_claim_namespaces(config, unique_only=True) == set()


def test_only_entity_unique_claims_count_as_declared_unique() -> None:
    config = teams(
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "court_metrics_team_id",
                    "column": "hoops_id",
                    "role": "entity_unique",
                },
                {"namespace": "loose_team_code", "column": "hoops_id", "role": "weak_signal"},
            ]
        }
    )

    assert mapping_claim_namespaces(config, unique_only=False) == {
        "court_metrics_team_id",
        "loose_team_code",
    }
    assert mapping_claim_namespaces(config, unique_only=True) == {"court_metrics_team_id"}


def test_a_mapping_with_identity_resolution_disabled_writes_no_claims() -> None:
    config = teams(
        identity_resolution={
            "enabled": False,
            "identifier_claims": [
                {
                    "namespace": "court_metrics_team_id",
                    "column": "hoops_id",
                    "role": "entity_unique",
                }
            ],
        }
    )

    assert mapping_claim_namespaces(config, unique_only=False) == set()
    assert mapping_claim_namespaces(config, unique_only=True) == set()
