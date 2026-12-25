"""A table nobody has mapped yet is a note at the pipeline border, not a blocker."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.ontology.asset_contracts.document_scope import UNCONFIGURED_DOCUMENT_REASON
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_ENTITIES_ONLY,
    OntologyAssetContract,
    OntologyContractComponent,
    is_unconfigured_document,
    is_unmapped_datatable,
)
from backend.modules.ontology.asset_contracts.tabular import UNMAPPED_TABLE_REASON

pytestmark = pytest.mark.unit


def _contract(kind: str, *components: OntologyContractComponent) -> OntologyAssetContract:
    return OntologyAssetContract(
        source_asset_kind=kind,
        source_asset_id=uuid.uuid4(),
        target_asset_key="ontology",
        mode=CONTRACT_MODE_ENTITIES_ONLY,
        components=components,
    )


def _projection(status: str, reason: str) -> OntologyContractComponent:
    return OntologyContractComponent(
        key="entity_projection_config", required=True, status=status, reason=reason
    )


def test_a_table_with_no_mapping_yet_is_unmapped() -> None:
    assert is_unmapped_datatable(
        _contract("datatable", _projection("missing", UNMAPPED_TABLE_REASON))
    )


def test_a_stale_mapping_still_blocks() -> None:
    contract = _contract(
        "datatable",
        _projection(
            "stale", "1 active tabular ontology mapping was approved against an older table schema."
        ),
    )
    assert not is_unmapped_datatable(contract)


def test_a_second_gap_besides_the_missing_mapping_still_blocks() -> None:
    contract = _contract(
        "datatable",
        _projection("missing", UNMAPPED_TABLE_REASON),
        OntologyContractComponent(
            key="entity_resolution_contract",
            required=True,
            status="missing",
            reason="No resolution contract for athlete.",
        ),
    )
    assert not is_unmapped_datatable(contract)


def test_documents_are_never_treated_as_unmapped_tables() -> None:
    assert not is_unmapped_datatable(
        _contract("document", _projection("missing", UNMAPPED_TABLE_REASON))
    )


def test_a_ready_contract_is_not_unmapped() -> None:
    assert not is_unmapped_datatable(_contract("datatable", _projection("configured", "ok")))


def _document_setup(reason: str) -> OntologyContractComponent:
    return OntologyContractComponent(
        key="document_extraction_configuration", required=True, status="missing", reason=reason
    )


def test_a_document_with_no_extraction_setup_is_a_note() -> None:
    contract = _contract("document", _document_setup(UNCONFIGURED_DOCUMENT_REASON))
    assert is_unconfigured_document(contract)


def test_a_half_finished_document_setup_still_blocks() -> None:
    contract = _contract(
        "document",
        _document_setup("Select allowed object types or explicitly choose unbounded extraction."),
    )
    assert not is_unconfigured_document(contract)


def test_tables_are_never_unconfigured_documents() -> None:
    contract = _contract("datatable", _document_setup(UNCONFIGURED_DOCUMENT_REASON))
    assert not is_unconfigured_document(contract)
