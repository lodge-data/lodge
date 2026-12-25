import pytest

from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    conflicting_property_paths,
    validate_property_conflict_rules,
)
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError


def test_conflicting_location_property_blocks_distinct_present_values() -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": ["city"],
            "normalization": "location_name",
        }
    ]

    assert (
        conflicting_property_paths(
            {"city": "St. Cloud, MN"},
            {"city": "Saint Cloud"},
            rules=rules,
        )
        == []
    )
    assert (
        conflicting_property_paths(
            {"city": "Mt. Morris, IL"},
            {"city": "Mount Morris"},
            rules=rules,
        )
        == []
    )
    assert (
        conflicting_property_paths(
            {"city": "Barlett"},
            {"city": "Bartlett"},
            rules=rules,
        )
        == []
    )
    assert (
        conflicting_property_paths(
            {"city": "Hull, Iowa"},
            {"city": "Hull"},
            rules=rules,
        )
        == []
    )
    assert conflicting_property_paths(
        {"city": "Sioux Center"},
        {"city": "Sioux City"},
        rules=rules,
    ) == ["city"]


def test_conflicting_property_rule_does_not_block_missing_values() -> None:
    rules = [{"kind": "conflicting_property", "path": "city"}]

    assert conflicting_property_paths({"city": "Madison"}, {}, rules=rules) == []
    assert conflicting_property_paths({}, {}, rules=rules) == []


def test_unrelated_rule_kinds_are_ignored() -> None:
    assert (
        conflicting_property_paths(
            {"city": "Madison"},
            {"city": "Milwaukee"},
            rules=[{"kind": "conflicting_hard_identifier", "path": "city"}],
        )
        == []
    )


def test_identifier_normalization_ignores_numeric_zero_padding() -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "fda_ims_plant_btu_number",
            "normalization": "identifier",
        }
    ]

    assert (
        conflicting_property_paths(
            {"fda_ims_plant_btu_number": "059"},
            {"fda_ims_plant_btu_number": "59"},
            rules=rules,
        )
        == []
    )
    assert conflicting_property_paths(
        {"fda_ims_plant_btu_number": "304-MB"},
        {"fda_ims_plant_btu_number": "304-SE"},
        rules=rules,
    ) == ["fda_ims_plant_btu_number"]


def test_identifier_normalization_does_not_fuzzy_match_suffixes() -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "plant",
            "normalization": "identifier",
        }
    ]

    assert conflicting_property_paths(
        {"plant": "145"},
        {"plant": "145-B"},
        rules=rules,
    ) == ["plant"]


def test_property_conflict_rule_validation_rejects_malformed_rules() -> None:
    with pytest.raises(InvalidResolutionContractError, match="non-empty path"):
        validate_property_conflict_rules(
            [{"kind": "conflicting_property", "normalization": "text"}]
        )
    with pytest.raises(InvalidResolutionContractError, match="unsupported normalization"):
        validate_property_conflict_rules(
            [
                {
                    "kind": "conflicting_property",
                    "path": "city",
                    "normalization": "approximate",
                }
            ]
        )


def test_address_normalization_accepts_format_variants_and_rejects_other_sites() -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "street_address",
            "normalization": "address",
        }
    ]

    assert (
        conflicting_property_paths(
            {"street_address": "N 4120 County Road AB"},
            {"street_address": "N4120 COUNTY RD AB"},
            rules=rules,
        )
        == []
    )
    assert (
        conflicting_property_paths(
            {"street_address": "W13340 CTH FF"},
            {"street_address": "W13340 COUNTY ROAD FF"},
            rules=rules,
        )
        == []
    )
    assert conflicting_property_paths(
        {"street_address": "7001 113th Avenue"},
        {"street_address": "10500 86TH AVE"},
        rules=rules,
    ) == ["street_address"]


def test_address_normalization_accepts_an_omitted_direction() -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "street_address",
            "normalization": "address",
        }
    ]

    assert (
        conflicting_property_paths(
            {"street_address": "4400 South Example Road"},
            {"street_address": "4400 Example Rd"},
            rules=rules,
        )
        == []
    )


def test_address_normalization_rejects_opposite_directions() -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "street_address",
            "normalization": "address",
        }
    ]

    assert conflicting_property_paths(
        {"street_address": "4400 South Example Road"},
        {"street_address": "4400 North Example Rd"},
        rules=rules,
    ) == ["street_address"]


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("901 E 4TH ST", "901 East Fourth Street"),
        ("7100 Saint Example Street", "7100 ST. EXAMPLE"),
        ("1 Example Dr.", "ONE EXAMPLE DRIVE"),
        ("2400 S Western Ave Suite 100", "2400 S. Western Avenue"),
        ("20,000 80th Avenue", "20000 80TH AVE"),
        ("1300 W 47TH PL", "1300 W. 47th Place"),
        ("N6120 HWY HH", "N6120 County Road HH"),
        ("1210 NW 4th Avenue", "1210 4TH AVE N.W."),
        ("2200 Sample Drive Southwest", "2200 SAMPLE DR SW"),
        ("11 Eleventh Street", "11 11TH ST"),
        ("2100 N. 22nd St. P.O. Box 1000", "2100 NORTH 22ND ST"),
        ("P.O. Box 100, 300 8th Street", "300 8TH ST"),
        ("W200 N12340 Industrial Drive", "W200N12340 INDUSTRIAL DR"),
        ("W200 N12340", "W200N12340 INDUSTRIAL DR"),
        ("1600 E 2 ST", "1600 East Second Street"),
        ("Highway 70 North", "12000 Highway 70 North"),
        ("West Main Street", "500 W Main St"),
        ("4th Street NE", "500 4TH ST NE"),
        ("N4120 County Road AB", "4120 County Rd AB"),
        ("M100 Highway C", "M100 County Road C"),
    ],
)
def test_address_normalization_accepts_common_regulatory_source_variants(
    left: str,
    right: str,
) -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "street_address",
            "normalization": "address",
        }
    ]

    assert (
        conflicting_property_paths(
            {"street_address": left},
            {"street_address": right},
            rules=rules,
        )
        == []
    )


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("506 9TH AVENUE EAST", "503 Ninth Avenue East"),
        ("500 Sample Rd", "1300 Example Park"),
        ("1300 W 47TH PL", "1200 W 48TH ST"),
        ("S70W12346 Example Dr", "S72 W12342 Example Drive"),
        ("Grant Street", "3200 S Example Road"),
    ],
)
def test_address_normalization_rejects_distinct_premises(
    left: str,
    right: str,
) -> None:
    rules = [
        {
            "kind": "conflicting_property",
            "path": "street_address",
            "normalization": "address",
        }
    ]

    assert conflicting_property_paths(
        {"street_address": left},
        {"street_address": right},
        rules=rules,
    ) == ["street_address"]


def test_source_declared_row_identity_does_not_define_real_world_identity() -> None:
    left = {
        "_tabular": {
            "mapping_id": "mapping-a",
            "identity": {"record_number": "F-0955-2024"},
        }
    }
    right = {
        "_tabular": {
            "mapping_id": "mapping-a",
            "identity": {"record_number": "F-0939-2024"},
        }
    }

    assert conflicting_property_paths(left, right, rules=[]) == []
