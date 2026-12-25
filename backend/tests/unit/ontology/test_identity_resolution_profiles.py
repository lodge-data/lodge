from __future__ import annotations

import pytest

import backend.modules.ontology.identity_resolution as ir


def test_resolution_profile_manifest_keeps_one_write_path() -> None:
    manifest = ir.resolution_profile_manifest(ir.RESOLUTION_PROFILE_AGENTIC_COMPREHENSIVE)

    assert manifest["name"] == "agentic_comprehensive"
    assert manifest["merge_authority"] == "entity_resolution_contract_and_graph_revision_activation"
    assert "entity_graph_revisions" in manifest["single_write_path"]
    assert [layer["name"] for layer in manifest["layers"]] == [
        "source_identifiers",
        "contract_validators",
        "splink_probabilistic_linkage",
        "llm_ambiguous_extraction_linking",
        "agentic_document_workflow",
    ]


def test_resolution_profile_metadata_defaults_preserve_existing_contract_semantics() -> None:
    assert (
        ir.resolution_profile_from_metadata({}, strategy="deterministic_only")
        == ir.RESOLUTION_PROFILE_STRUCTURED_DETERMINISTIC
    )
    assert (
        ir.resolution_profile_from_metadata({}, strategy="probabilistic_auto")
        == ir.RESOLUTION_PROFILE_STRUCTURED_PROBABILISTIC
    )

    metadata = ir.metadata_with_resolution_profile(
        {"source": "test"},
        resolution_profile=ir.RESOLUTION_PROFILE_HYBRID_SEMANTIC,
    )
    assert metadata == {"source": "test", "resolution_profile": "hybrid_semantic"}
    assert ir.resolution_profile_from_metadata(metadata, strategy="deterministic_only") == (
        ir.RESOLUTION_PROFILE_HYBRID_SEMANTIC
    )


def test_unknown_resolution_profile_is_rejected() -> None:
    with pytest.raises(ir.InvalidResolutionContractError, match="unknown resolution_profile"):
        ir.normalize_resolution_profile("llm_magic")
