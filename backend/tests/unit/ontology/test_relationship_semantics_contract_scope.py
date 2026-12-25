"""The v4 relationship contract rebuilds only mappings whose output can differ."""

from __future__ import annotations

import uuid

import pytest

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.materialization_semantics import (
    RELATIONSHIP_IDENTITY_CONTRACT,
    RELATIONSHIP_IDENTITY_OPTION,
    relationship_semantics_current,
)

_V3 = "exact_contributions_snapshot_types_v3"


def _mapping(aggregation: str | None, *, relationships: bool = True) -> TabularOntologyMapping:
    config: dict = {"entity_type": "game"}
    if aggregation is not None:
        config["aggregation"] = aggregation
    if relationships:
        config["relationship_mappings"] = [{"relationship_type": "home_team"}]
    return TabularOntologyMapping(
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        name="games",
        mapping_config=config,
    )


@pytest.mark.parametrize("aggregation", [None, "row_per_entity"])
def test_single_row_mapping_keeps_its_v3_outputs(aggregation: str | None) -> None:
    mapping = _mapping(aggregation)

    assert relationship_semantics_current({RELATIONSHIP_IDENTITY_OPTION: _V3}, mapping)


@pytest.mark.parametrize("aggregation", ["time_series", "aggregate_per_identity"])
def test_multi_row_mapping_rebuilds_its_v3_outputs(aggregation: str) -> None:
    mapping = _mapping(aggregation)

    assert not relationship_semantics_current({RELATIONSHIP_IDENTITY_OPTION: _V3}, mapping)
    assert relationship_semantics_current(
        {RELATIONSHIP_IDENTITY_OPTION: RELATIONSHIP_IDENTITY_CONTRACT}, mapping
    )


def test_older_contracts_and_missing_stamps_stay_stale() -> None:
    mapping = _mapping("row_per_entity")

    assert not relationship_semantics_current(
        {RELATIONSHIP_IDENTITY_OPTION: "exact_contributions_snapshot_types_v2"}, mapping
    )
    assert not relationship_semantics_current({}, mapping)


def test_entity_only_mapping_is_always_current() -> None:
    assert relationship_semantics_current({}, _mapping("time_series", relationships=False))
