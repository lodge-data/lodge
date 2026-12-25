"""An entity type fed by many mappings keeps one source-defined key per mapping."""

import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types import (
    MAX_COMPOSITE_KEYS_PER_CONTRACT,
    InvalidResolutionContractError,
    normalize_composite_key_config,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    MAX_SOURCE_DEFINED_COMPOSITE_KEYS_PER_CONTRACT,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def _key(index: int, *, source: dict | None = None, scope: str | None = None) -> dict:
    return {
        "name": f"key_{index}",
        **({"scope": scope} if scope else {}),
        "components": [{"kind": "source_asset_id"}, {"kind": "property", "path": ["ticker"]}],
        "source": source or {},
    }


def _mapping_source(index: int) -> dict:
    return {
        "kind": "tabular_mapping",
        "mapping_id": str(uuid.UUID(int=index)),
        "datatable_id": str(uuid.UUID(int=10_000 + index)),
    }


def test_declared_keys_stay_capped() -> None:
    normalize_composite_key_config(
        {"keys": [_key(i) for i in range(MAX_COMPOSITE_KEYS_PER_CONTRACT)]}
    )
    with pytest.raises(InvalidResolutionContractError, match="declared keys"):
        normalize_composite_key_config(
            {"keys": [_key(i) for i in range(MAX_COMPOSITE_KEYS_PER_CONTRACT + 1)]}
        )


def test_source_defined_keys_follow_the_mapping_count() -> None:
    keys = [_key(i, source=_mapping_source(i)) for i in range(54)]
    assert len(normalize_composite_key_config({"keys": keys})["keys"]) == 54

    too_many = [
        _key(i, source=_mapping_source(i))
        for i in range(MAX_SOURCE_DEFINED_COMPOSITE_KEYS_PER_CONTRACT + 1)
    ]
    with pytest.raises(InvalidResolutionContractError, match="source-defined keys"):
        normalize_composite_key_config({"keys": too_many})


def test_declared_keys_do_not_borrow_the_source_defined_allowance() -> None:
    keys = [_key(i, source=_mapping_source(i)) for i in range(40)]
    keys += [_key(100 + i) for i in range(MAX_COMPOSITE_KEYS_PER_CONTRACT + 1)]
    with pytest.raises(InvalidResolutionContractError, match="declared keys"):
        normalize_composite_key_config({"keys": keys})


@pytest.mark.parametrize(
    "forged",
    [
        {"kind": "tabular_mapping"},
        {"kind": "tabular_mapping", "mapping_id": "m1", "datatable_id": "d1"},
        {"kind": "tabular_mapping", "mapping_id": str(uuid.uuid4())},
    ],
)
def test_a_source_label_without_a_scoped_table_counts_as_declared(forged: dict) -> None:
    # Only a key confined to one source table earns the larger allowance; a
    # label alone would let a hand-written contract carry 256 full scans.
    keys = [_key(i, source=forged) for i in range(MAX_COMPOSITE_KEYS_PER_CONTRACT + 1)]
    with pytest.raises(InvalidResolutionContractError, match="declared keys"):
        normalize_composite_key_config({"keys": keys})


def test_project_scoped_mapping_keys_count_as_declared() -> None:
    keys = [
        {
            **_key(i, source=_mapping_source(i), scope="project"),
            "components": [{"kind": "property", "path": ["ticker"]}],
        }
        for i in range(MAX_COMPOSITE_KEYS_PER_CONTRACT + 1)
    ]
    with pytest.raises(InvalidResolutionContractError, match="declared keys"):
        normalize_composite_key_config({"keys": keys})


def test_contract_sync_holds_one_key_per_mapping_beyond_sixteen(
    db_session: Session, project: Project
) -> None:
    mappings = [
        source_mapping(
            db_session, project, entity_type="market_instrument", identity_columns=["ticker"]
        )[1]
        for _ in range(MAX_COMPOSITE_KEYS_PER_CONTRACT + 4)
    ]

    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session, mapping=mappings[-1], tenant_id=project.tenant_id
    )

    assert contract is not None
    keys = contract.composite_key_config["keys"]
    assert len(keys) == len(mappings)
    assert {key["source"]["mapping_id"] for key in keys} == {str(m.id) for m in mappings}
    # A second sync finds the contract already states this identity.
    again = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session, mapping=mappings[0], tenant_id=project.tenant_id
    )
    assert again is not None and again.id == contract.id
