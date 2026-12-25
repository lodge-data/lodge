"""Source conversions and stored-value corruption are distinguished in proofs."""

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
    timeline_row_digests,
)
from backend.modules.ontology.timeseries.cache_write import _render_values


def digest(columns, types, *, source=True):
    return timeline_row_digests(columns, types, source_values=source, check_cancel=lambda: None)


def test_source_and_cache_values_match_writer_conversions():
    source = [
        ["1.5", None, float("nan"), "invalid", float("inf"), -0.0],
        [42, None, float("nan"), 'quote" slash\\', "\U0001f600", "NULL"],
        ["false", 0, None, float("nan"), 1, False],
    ]
    cached = [
        [1.5, None, None, None, float("inf"), -0.0],
        ["42", None, None, 'quote" slash\\', "\U0001f600", "NULL"],
        [True, False, None, None, True, False],
    ]
    types = ["number", "string", "boolean"]
    for before, after, kind in zip(source, cached, types, strict=True):
        assert _render_values(before, kind) == _render_values(after, kind)
    assert digest(source, types) == digest(cached, types, source=False)


@pytest.mark.parametrize(
    "value,kind",
    [(float("nan"), "number"), (1, "number"), ("1", "number"), (1, "boolean"), (False, "string")],
)
def test_corrupt_cache_values_are_not_normalized_into_a_match(value, kind):
    with pytest.raises(ValueError, match="typed cache contract"):
        digest([[value]], [kind], source=False)


def test_changed_value_order_null_and_signed_zero_have_distinct_proofs():
    values = [None, 0.0, -0.0, 1.0, -1.0, float("inf"), -float("inf")]
    proofs = digest([values], ["number"], source=False)
    assert len(set(proofs)) == len(values)
    assert digest([list(reversed(values))], ["number"], source=False) == list(reversed(proofs))
    assert digest([["NULL"]], ["string"]) != digest([[None]], ["string"])


@pytest.mark.parametrize(
    "columns,types",
    [
        ([], []),
        ([[]] * 1025, ["number"] * 1025),
        ([[1]], []),
        ([[1], []], ["number"] * 2),
        ([[1]], ["datetime"]),
        ([[0] * 1001] * 1000, ["number"] * 1000),
    ],
)
def test_invalid_or_oversized_input_fails_closed(columns, types):
    with pytest.raises(ValueError):
        digest(columns, types)


def test_text_bound_and_cancellation_are_enforced():
    with pytest.raises(ValueError, match="text bound"):
        digest([["x" * (8 * 1024 * 1024 + 1)]], ["string"])
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        timeline_row_digests([[1.0] * 256], ["number"], source_values=False, check_cancel=cancel)


def matrix_fixture():
    from datetime import datetime
    from types import SimpleNamespace

    definitions = [
        SimpleNamespace(property_name=name, value_type=kind, timestamp_column="date")
        for name, kind in [("a", "number"), ("b", "string"), ("c", "boolean")]
    ]
    matrix = SimpleNamespace(
        property_names=["a", "b", "c"],
        value_types=["number", "string", "boolean"],
        timestamp_column="date",
        observed_at=[datetime(2020, 1, 1), None],
        value_number=[[1.0, None], [None, None], [None, None]],
        value_string=[[None, None], ["text", None], [None, None]],
        value_boolean=[[None, None], [None, None], [True, None]],
        value_datetime=[[None, None], [None, None], [None, None]],
    )
    return matrix, definitions


def test_matrix_matches_typed_source_values():
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        matrix_observations,
    )
    from backend.modules.ontology.timeseries.cache_source import _timestamp_micros

    matrix, definitions = matrix_fixture()
    rows = list(matrix_observations(matrix, definitions, check_cancel=lambda: None))
    expected = digest(
        [[1.0, None], ["text", None], [True, None]], ["number", "string", "boolean"], source=False
    )
    assert rows == [
        (int(_timestamp_micros(matrix.observed_at[0])), expected[0]),
        (None, expected[1]),
    ]


@pytest.mark.parametrize(
    "damage",
    [
        "name",
        "kind",
        "axis",
        "dimension",
        "length",
        "lane",
        "numeric",
        "timestamp",
        "zone",
        "bound",
    ],
)
def test_matrix_rejects_misaligned_or_corrupt_values(damage):
    from datetime import timezone

    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        matrix_observations,
    )

    matrix, definitions = matrix_fixture()
    if damage == "name":
        matrix.property_names.reverse()
    elif damage == "kind":
        matrix.value_types.reverse()
    elif damage == "axis":
        matrix.timestamp_column = "other"
    elif damage == "dimension":
        matrix.value_string.pop()
    elif damage == "length":
        matrix.value_string[0].pop()
    elif damage == "lane":
        matrix.value_boolean[0][0] = True
    elif damage == "numeric":
        matrix.value_number[0][0] = "1"
    elif damage == "timestamp":
        matrix.observed_at[0] = "2020-01-01"
    elif damage == "zone":
        matrix.observed_at[0] = matrix.observed_at[0].replace(tzinfo=timezone.utc)
    else:
        matrix.observed_at = [None] * 333334
    with pytest.raises(ValueError):
        list(matrix_observations(matrix, definitions, check_cancel=lambda: None))


@pytest.mark.parametrize(
    "damage", [None, "missing", "duplicate", "timestamps", "lane", "type", "length"]
)
def test_legacy_property_arrays_match_matrix_and_reject_incomplete_alignment(damage):
    from types import SimpleNamespace

    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        legacy_observations,
        matrix_observations,
    )

    matrix, definitions = matrix_fixture()
    caches = [
        SimpleNamespace(
            property_name=definition.property_name,
            value_type=definition.value_type,
            observed_at=list(matrix.observed_at),
            **{
                "value_" + kind: getattr(matrix, "value_" + kind)[index]
                if kind == definition.value_type
                else None
                for kind in ("number", "string", "boolean", "datetime")
            },
        )
        for index, definition in enumerate(definitions)
    ]
    if damage == "missing":
        caches.pop()
    elif damage == "duplicate":
        caches[1] = caches[0]
    elif damage == "timestamps":
        caches[1].observed_at.reverse()
    elif damage == "lane":
        caches[0].value_string = []
    elif damage == "type":
        caches[0].value_type = "string"
    elif damage == "length":
        caches[0].value_number = []
    if damage:
        with pytest.raises(ValueError):
            list(legacy_observations(caches, definitions, check_cancel=lambda: None))
    else:
        assert list(legacy_observations(caches, definitions, check_cancel=lambda: None)) == list(
            matrix_observations(matrix, definitions, check_cancel=lambda: None)
        )


@pytest.mark.parametrize(
    "values",
    [
        [0, 1, -1, 2**53 + 1],
        [True, False, True],
        [0.0, -0.0, float("nan"), float("inf"), -float("inf")],
        [1.5, None, -0.0],
        ["1_000", "invalid", None, "-Infinity"],
        [[1], [1, 2], 1.5],
        [[1, 2], [3, 4]],
    ],
)
def test_numeric_native_and_fallback_paths_match_normal_cache_writer(values):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        _source_cache_value,
    )

    expected = [_source_cache_value(value, "number") for value in values]
    assert digest([values], ["number"]) == digest([expected], ["number"], source=False)


def test_digest_handles_empty_rows_no_numbers_and_definition_type_order():
    assert digest([[], []], ["number", "string"]) == []
    assert digest([[]], ["boolean"]) == []
    assert digest([["hello", None], [True, False]], ["string", "boolean"]) == digest(
        [["hello", None], [True, False]], ["string", "boolean"], source=False
    )
    assert digest([[1.0], ["x"]], ["number", "string"]) != digest(
        [["x"], [1.0]], ["string", "number"]
    )
    assert digest([[1.0], [2.0]], ["number", "number"]) != digest(
        [[2.0], [1.0]], ["number", "number"]
    )


def test_numeric_encoding_uses_portable_bytes_and_null_mask():
    import hashlib
    import struct

    expected = hashlib.sha256(
        b"timeline-values-v2\0"
        + hashlib.sha256(b"number,number,number").digest()
        + b"\x01"
        + struct.pack(">ddd", 0.0, -0.0, float("inf"))
        + b"[]"
    ).digest()
    assert digest([[None], [-0.0], [float("inf")]], ["number"] * 3) == [expected]
