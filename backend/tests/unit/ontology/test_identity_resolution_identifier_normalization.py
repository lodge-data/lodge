import pytest

import backend.modules.ontology.identity_resolution as ir
from backend.modules.ontology.identity_resolution import InvalidIdentityNamespaceError
from backend.modules.ontology.identity_resolution.types_constants import (
    DEFAULT_IDENTITY_NAMESPACES,
)
from backend.modules.ontology.identity_resolution.types_identifiers import (
    CUSTOM_NORMALIZED_NAMESPACES,
)


def test_orcid_url_normalizes_to_canonical_orcid() -> None:
    assert (
        ir.normalize_identifier_value("orcid", "https://orcid.org/0000-0002-9057-7449")
        == "0000-0002-9057-7449"
    )


def test_custom_namespace_normalizes_to_registry_key() -> None:
    assert (
        ir.normalize_namespace_name("FDA Recalled Product Record ID")
        == "fda_recalled_product_record_id"
    )
    assert ir.normalize_identifier_value("fda_recalled_product_record_id", " F-001  ") == "f-001"


@pytest.mark.parametrize("value", ["", "x" * 81])
def test_invalid_custom_namespace_is_rejected(value: str) -> None:
    with pytest.raises(InvalidIdentityNamespaceError):
        ir.normalize_namespace_name(value)


@pytest.mark.parametrize(
    "alias",
    [
        "phone",
        "Phone Number",
        "telephone",
        "mobile",
        "mobile_phone",
        "cell",
        "cell_phone",
    ],
)
def test_phone_aliases_resolve_to_phone_namespace(alias: str) -> None:
    assert ir.normalize_namespace_name(alias) == "phone"


def test_phone_is_a_registered_default_namespace() -> None:
    (phone,) = [ns for ns in DEFAULT_IDENTITY_NAMESPACES if ns["name"] == "phone"]
    assert phone["display_name"] == "Phone number"
    assert {"phone_number", "mobile", "mobile_phone", "cell", "cell_phone"} <= set(phone["aliases"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("(608) 555-0101", "+16085550101"),
        ("+16085550101", "+16085550101"),
        ("608.555.0101", "+16085550101"),
        ("1-608-555-0101", "+16085550101"),
        ("+1 (608) 555-0101", "+16085550101"),
        ("tel:+1-608-555-0101", "+16085550101"),
        ("(608) 555-0101 x123", "+16085550101"),
        ("608-555-0101 ext. 123", "+16085550101"),
        ("608-555-0101 Extension 7", "+16085550101"),
        ("608-555-0101#45", "+16085550101"),
        (6085550101, "+16085550101"),
        (6085550101.0, "+16085550101"),
        ("+44 20 7946 0958", "+442079460958"),
        ("+6085550101", "+6085550101"),
        ("555-0101", "5550101"),
        ("442079460958", "442079460958"),
    ],
)
def test_phone_normalizes_to_e164(raw: object, expected: str) -> None:
    normalized = ir.normalize_identifier_value("phone", raw)
    assert normalized == expected
    assert ir.normalize_identifier_value("phone", normalized) == normalized


@pytest.mark.parametrize(
    "raw",
    ["555-010", "N/A", "x123", "ext. 1234567", "+1234567890123456", "1-800-FLOWERS"],
)
def test_phone_rejects_values_outside_e164_digit_bounds(raw: str) -> None:
    with pytest.raises(InvalidIdentityNamespaceError):
        ir.normalize_identifier_value("phone", raw)


def test_phone_rejects_oversized_value_before_pattern_matching() -> None:
    with pytest.raises(InvalidIdentityNamespaceError, match="longer than"):
        ir.normalize_identifier_value("phone", "1" + " " * 100_000 + "2")


def test_custom_normalized_namespaces_match_the_normalizer() -> None:
    """SQL backfill defers exactly the namespaces the generic form would misstore."""

    sample = "  Mixed  Case 1234567 "
    generic = "mixed case 1234567"
    for namespace in DEFAULT_IDENTITY_NAMESPACES:
        name = namespace["name"]
        try:
            custom = ir.normalize_identifier_value(name, sample) != generic
        except InvalidIdentityNamespaceError:
            custom = True
        assert custom == (name in CUSTOM_NORMALIZED_NAMESPACES), name
