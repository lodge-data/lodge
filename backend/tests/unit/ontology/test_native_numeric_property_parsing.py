"""Native numeric values must never pass through fuzzy text extraction."""

import math
from decimal import Decimal

import pytest

from backend.modules.ontology.property_values.parsing import parse_property_value


@pytest.mark.parametrize(
    "raw",
    [
        0,
        -(2**63),
        2**53 + 1,
        10**30 + 1,
        1e-8,
        -2.5e-7,
        1e20,
        -0.0,
        Decimal("1.23000000000000000000001E-8"),
        Decimal("1000000000000000000000000000001"),
    ],
)
def test_native_finite_numbers_preserve_exact_value_and_text(raw):
    parsed = parse_property_value(raw, value_type="number")
    assert parsed.parse_status == "parsed"
    assert parsed.value_number == raw
    assert type(parsed.value_number) is type(raw)
    assert parsed.raw_text == str(raw)
    assert parsed.value_text == str(raw).strip()
    if isinstance(raw, float) and raw == 0:
        assert math.copysign(1, parsed.value_number) == math.copysign(1, raw)


@pytest.mark.parametrize(
    "raw",
    [
        True,
        False,
        float("inf"),
        -float("inf"),
        float("nan"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
    ],
)
def test_boolean_and_nonfinite_numbers_remain_unparsed(raw):
    parsed = parse_property_value(raw, value_type="number")
    assert parsed.parse_status == "unparsed"
    assert parsed.value_number is None
    assert parsed.raw_text == str(raw)
    assert parsed.value_text == str(raw).strip()


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1e3", 1.0),
        ("1e-8", 1.0),
        ("-2.5e-7", -2.5),
        (".75", 75.0),
        ("$1,200.50 students", 1200.5),
        ("12%", 12.0),
        ("\t\u00a0123\u2003", 123.0),
    ],
)
def test_fuzzy_string_parsing_is_unchanged(raw, expected):
    parsed = parse_property_value(raw, value_type="number")
    assert parsed.value_number == expected
    assert parsed.raw_text == raw
    assert parsed.value_text == raw.strip()


def test_native_number_semantics_are_part_of_coverage_fingerprint(monkeypatch):
    import inspect

    from backend.modules.ontology.property_values import parsing
    from backend.modules.ontology.tabular_mapping import property_index_coverage as coverage

    source = inspect.getsource(parsing)
    current = coverage._parser_fingerprint.__wrapped__()
    start = source.index("        number: int | float | Decimal | None")
    end = source.index("        if number is None:", start)
    legacy = source[:start] + "        number = _parse_number(stripped)\n" + source[end:]
    with monkeypatch.context() as previous:
        previous.setattr(coverage.inspect, "getsource", lambda module: legacy)
        assert coverage._parser_fingerprint.__wrapped__() != current
    with monkeypatch.context() as comment:
        comment.setattr(
            coverage.inspect, "getsource", lambda module: source + "\n# no semantic change\n"
        )
        assert coverage._parser_fingerprint.__wrapped__() == current
