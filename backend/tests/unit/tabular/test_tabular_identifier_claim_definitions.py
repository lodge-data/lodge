"""Identifier claims add keys to a mapping; they never take its identity away.

Declaring ``identity_resolution`` used to switch off the key the mapping's
identity columns produce, so a lone claim (default role composite_component)
left the mapping with no identity and a 422 phrased for resolution contracts.
Misspelt keys such as ``"entity_unique": true`` were silently ignored.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_QA_SAMPLE,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    compile_tabular_source_identity_contract,
    reject_unknown_identity_keys,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    property_named_claim_namespaces,
)

pytestmark = pytest.mark.unit


def _config(identity_resolution: dict[str, Any]) -> dict[str, Any]:
    return {
        "entity_type": "certification",
        "identity_columns": ["cert_id"],
        "property_mappings": [{"property": "cert_code", "column": "code", "type": "string"}],
        "identity_resolution": identity_resolution,
    }


def _key_columns(contract: Any) -> list[list[dict[str, Any]]]:
    return [key["components"] for key in contract.composite_key_config.get("keys", [])]


def test_a_lone_claim_keeps_the_identity_column_key() -> None:
    contract = compile_tabular_source_identity_contract(
        mapping_config=_config(
            {"identifier_claims": [{"namespace": "cert_code", "column": "code"}]}
        )
    )
    assert contract is not None
    assert contract.strategy == RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
    assert _key_columns(contract) == [
        [
            {"kind": "source_asset_id"},
            {"kind": "property", "path": ["_tabular", "identity", "cert_id"]},
        ]
    ]


def test_an_entity_unique_claim_adds_no_key() -> None:
    contract = compile_tabular_source_identity_contract(
        mapping_config=_config(
            {
                "identifier_claims": [
                    {"namespace": "cert_code", "column": "code", "role": "entity_unique"}
                ]
            }
        )
    )
    assert contract is not None
    assert contract.composite_key_config == {}


def test_weak_signal_claims_stay_a_qa_sample_contract() -> None:
    contract = compile_tabular_source_identity_contract(
        mapping_config=_config(
            {
                "identifier_claims": [
                    {"namespace": "cert_code", "column": "code", "role": "weak_signal"}
                ]
            }
        )
    )
    assert contract is not None
    assert contract.strategy == RESOLUTION_STRATEGY_QA_SAMPLE
    assert contract.composite_key_config == {}


def test_empty_claims_still_compile_to_no_contract() -> None:
    assert (
        compile_tabular_source_identity_contract(mapping_config=_config({"identifier_claims": []}))
        is None
    )


def test_switching_the_identity_key_off_explains_the_fix_in_mapping_terms() -> None:
    with pytest.raises(InvalidResolutionContractError) as excinfo:
        compile_tabular_source_identity_contract(
            mapping_config=_config(
                {
                    "composite_from_identity_columns": False,
                    "identifier_claims": [{"namespace": "cert_code", "column": "code"}],
                }
            )
        )
    message = str(excinfo.value)
    assert '"role": "entity_unique"' in message
    assert "composite_key_config" not in message


def test_a_role_written_as_a_flag_names_the_role_key() -> None:
    with pytest.raises(InvalidResolutionContractError) as excinfo:
        reject_unknown_identity_keys(
            {
                "identifier_claims": [
                    {"namespace": "cert_code", "column": "code", "entity_unique": True}
                ]
            }
        )
    message = str(excinfo.value)
    assert "identifier_claims[0] has unknown key(s) ['entity_unique']" in message
    assert "write \"role\": 'entity_unique'" in message


def test_unknown_definition_keys_are_rejected() -> None:
    with pytest.raises(InvalidResolutionContractError, match=r"unknown key\(s\) \['claims'\]"):
        reject_unknown_identity_keys({"claims": []})


def test_lodge_written_repair_history_is_accepted() -> None:
    reject_unknown_identity_keys(
        {"composite_from_identity_columns": True, "repair_history": [{"repaired_at": "2026-11-09"}]}
    )


def test_a_saved_config_with_a_stray_key_still_compiles() -> None:
    """Materialization and repairs compile saved configs; only writes refuse stray keys."""
    contract = compile_tabular_source_identity_contract(
        mapping_config=_config({"composite_from_identity_columns": True, "legacy_note": "x"})
    )
    assert contract is not None


def test_only_namespaces_named_after_their_mapped_property_are_registrable() -> None:
    config = _config(
        {
            "identifier_claims": [
                {"namespace": "cert_code", "column": "code"},
                {"namespace": "cert_code_test", "column": "code"},
                {"namespace": "cert_id", "column": "cert_id"},
            ]
        }
    )
    assert property_named_claim_namespaces(config) == {"cert_code"}
