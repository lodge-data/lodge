from decimal import Decimal

import pytest

from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
)


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("BIGINT", 101.0, 101),
        ("BIGINT", 101, 101),
        ("BIGINT", Decimal("101.000"), 101),
        ("DOUBLE", 123, 123.0),
        ("DOUBLE", 1.25, 1.25),
        ("FLOAT", 1.25, 1.25),
        ("FLOAT4", 1.25, 1.25),
        ("TEXT", "00123", "00123"),
        ("TEXT", "123.0", "123.0"),
        ("BOOLEAN", True, True),
        ("DECIMAL(20,4)", Decimal("1234567890123456.1234"), "1234567890123456.1234"),
        ("DECIMAL(20,4)", "1234567890123456.1234", "1234567890123456.1234"),
        ("DECIMAL(10,2)", Decimal("1.2"), "1.20"),
        ("DECIMAL(10,2)", 1.5, "1.50"),
        ("BIGINT", None, None),
        ("BIGINT", "", ""),
    ],
)
def test_target_representation_preserves_lossless_values(kind, value, expected):
    result = coerce_target_identity({"target_id": value}, {"target_id": kind})
    assert result == {"target_id": expected}
    assert type(result["target_id"]) is type(expected)


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("BIGINT", 1.5),
        ("BIGINT", True),
        ("BIGINT", "00123"),
        ("BIGINT", float("nan")),
        ("BIGINT", float("inf")),
        ("BIGINT", float(2**54)),
        ("BIGINT", 2**63),
        ("SMALLINT", 32768),
        ("DOUBLE", 2**53 + 1),
        ("DOUBLE", True),
        ("FLOAT", 0.1),
        ("FLOAT4", 0.1),
        ("DOUBLE", Decimal("0.1")),
        ("TEXT", 123),
        ("BOOLEAN", 1),
        ("DECIMAL(10,2)", "001.20"),
        ("DECIMAL(10,2)", Decimal("1.001")),
        ("DECIMAL(10,2)", 0.1),
        ("DECIMAL(4,2)", Decimal("100")),
        ("DECIMAL(10,2)", True),
        ("DECIMAL(10,2)", [1, 2]),
        ("DECIMAL(10,2)", {"value": 1}),
    ],
)
def test_unsafe_conversion_does_not_resolve_an_identity(kind, value):
    assert coerce_target_identity({"id": value}, {"id": kind}) is None


def test_composite_keys_keep_text_and_null_components():
    assert coerce_target_identity(
        {"number": 12.0, "code": "0012", "optional": None},
        {"number": "BIGINT", "code": "TEXT", "optional": "BIGINT"},
    ) == {"number": 12, "code": "0012", "optional": None}
    assert (
        coerce_target_identity(
            {"number": 12.5, "code": "0012"}, {"number": "BIGINT", "code": "TEXT"}
        )
        is None
    )


@pytest.mark.parametrize("source_type", ["TEXT", "VARCHAR", ""])
def test_serialized_text_is_never_restored_as_decimal(source_type):
    assert coerce_target_identity({"id": "101.00"}, {"id": "BIGINT"}, {"id": source_type}) is None
    assert coerce_target_identity({"id": "00101"}, {"id": "BIGINT"}, {"id": source_type}) is None


def test_serialized_decimal_retains_target_text_spelling():
    assert coerce_target_identity({"id": "101.00"}, {"id": "TEXT"}, {"id": "DECIMAL(12,2)"}) == {
        "id": "101.00"
    }


def test_native_dimension_preserves_decimal_without_rounding():
    from decimal import Decimal

    import pyarrow as pa

    from backend.modules.ontology.tabular_mapping.materialization.native_dimension_load import (
        _coerce_record,
    )

    value = Decimal("12345678901234567890.12")
    assert _coerce_record({"id": value}, ["id"], [pa.decimal128(22, 2)]) == {"id": value}
    assert _coerce_record({"id": Decimal("NaN")}, ["id"], [pa.decimal128(22, 2)]) is None
