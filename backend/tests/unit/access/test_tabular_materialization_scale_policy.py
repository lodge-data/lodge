from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.scale_policy import (
    LARGE_MATERIALIZATION_ROWS,
    large_materialization_policy,
    optimize_large_materialization,
)


def _validation(*, aggregation: str = "row_per_entity") -> MappingValidation:
    return MappingValidation(
        entity_type="game",
        identity_columns=["game_id"],
        name_column="game_name",
        property_mappings=[],
        relationship_mappings=[],
        aggregation=aggregation,
    )


def test_large_materialization_keeps_configured_modes() -> None:
    optimized = optimize_large_materialization(
        _validation(),
        row_count=LARGE_MATERIALIZATION_ROWS,
        mapping_config={},
    )

    assert optimized == _validation()


def test_every_large_aggregation_keeps_configured_modes() -> None:
    for aggregation in (
        "row_per_entity",
        "latest_per_identity",
        "aggregate_per_identity",
        "time_series",
    ):
        validation = _validation(aggregation=aggregation)

        optimized = optimize_large_materialization(
            validation,
            row_count=LARGE_MATERIALIZATION_ROWS,
            mapping_config={"aggregation": aggregation},
        )

        assert optimized == validation


def test_large_materialization_preserves_explicit_modes() -> None:
    validation = _validation()
    optimized = optimize_large_materialization(
        validation,
        row_count=LARGE_MATERIALIZATION_ROWS,
        mapping_config={
            "property_provenance_mode": "property",
            "profile_consolidation_mode": "inline",
        },
    )

    assert optimized.property_provenance_mode == "property"
    assert optimized.profile_consolidation_mode == "inline"


def test_large_materialization_policy_records_implementation_without_override() -> None:
    policy = large_materialization_policy(
        _validation(),
        row_count=LARGE_MATERIALIZATION_ROWS,
        mapping_config={
            "property_provenance_mode": "property",
            "profile_consolidation_mode": "inline",
        },
    )

    assert policy["admitted"] is True
    assert policy["effective"] == {
        "property_provenance_mode": "property",
        "profile_consolidation_mode": "inline",
    }
    assert policy["overrides"] == {
        "property_provenance_mode": False,
        "profile_consolidation_mode": False,
    }
    assert policy["implementations"] == {
        "property_provenance": "set_based_spill",
        "profile_consolidation": "paged_resumable",
    }
    assert policy["explicit_request"] == {
        "property_provenance_mode": True,
        "profile_consolidation_mode": True,
    }


def test_small_materialization_keeps_inline_property_defaults() -> None:
    validation = _validation()

    assert (
        optimize_large_materialization(
            validation,
            row_count=LARGE_MATERIALIZATION_ROWS - 1,
            mapping_config={},
        )
        == validation
    )
