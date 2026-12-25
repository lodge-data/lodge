"""A JSON feed is under no obligation to keep a field one type.

The failure this pins is a real one: the ADS-B military flights connector had
never once succeeded, because ``alt_baro`` arrives as an integer for an
aircraft in flight and the string ``"ground"`` for one that has landed.
pyarrow refused the frame and the whole sync was lost, 483 rows discarded
because 19 of them disagreed.
"""

import pandas as pd
import pytest

from backend.core.tables.storage.parquet import (
    _is_missing,
    _mixed_object_columns,
    _widen_mixed_columns,
)


def test_nan_is_missing_not_a_second_type():
    # The trap: pandas stores a missing string as float NaN, so a plain column
    # of strings with gaps looks like it holds two types. Counting NaN as a
    # value would widen it and write the literal text "nan" into every gap.
    frame = pd.DataFrame({"squawk": ["7500", None, "1200", float("nan")]})
    assert _mixed_object_columns(frame) == []
    assert _is_missing(None) and _is_missing(float("nan"))
    assert not _is_missing(0) and not _is_missing("")


def test_int_and_float_are_one_kind():
    frame = pd.DataFrame({"alt": [1025, 125.5, 27325, None]})
    assert _mixed_object_columns(frame) == []


def test_number_beside_string_is_mixed():
    frame = pd.DataFrame({"alt_baro": [1025, "ground", 27325, None]})
    assert _mixed_object_columns(frame) == ["alt_baro"]


def test_nested_values_are_left_alone():
    # pyarrow stores lists natively; widening one would replace the structure
    # with its repr.
    frame = pd.DataFrame({"nav_modes": [["tcas"], None, ["althold", "tcas"]]})
    assert _mixed_object_columns(frame) == []


def test_widening_preserves_every_value_and_every_gap():
    frame = pd.DataFrame(
        {"alt_baro": [1025, "ground", None, 27325], "clean": ["a", "b", "c", "d"]}
    )
    widened = _widen_mixed_columns(frame, ["alt_baro"])
    assert list(widened["alt_baro"]) == ["1025", "ground", None, "27325"]
    # The clean column keeps its own type; only the named column is touched.
    assert list(widened["clean"]) == ["a", "b", "c", "d"]
    # And the caller's frame is not mutated.
    assert frame["alt_baro"][0] == 1025


def test_the_adsb_shape_encodes_only_after_widening():
    import io

    frame = pd.DataFrame({"alt_baro": [1025] * 20 + ["ground"] * 3})
    with pytest.raises(Exception):
        frame.to_parquet(io.BytesIO(), engine="pyarrow", index=False)
    mixed = _mixed_object_columns(frame)
    assert mixed == ["alt_baro"]
    _widen_mixed_columns(frame, mixed).to_parquet(
        io.BytesIO(), engine="pyarrow", index=False
    )

def test_nested_after_a_scalar_disagreement_is_still_left_alone():
    # The ordering that a short-circuit gets wrong. Scanning stops as soon as
    # two scalar kinds are seen, so a list appearing LATER in the column is
    # never noticed, the column is widened, and [1, 2, 3] becomes the string
    # "[1, 2, 3]". Structure loss, on the very sync meant to rescue the write.
    frame = pd.DataFrame({"payload": [1, "ground", [1, 2, 3]]})
    assert _mixed_object_columns(frame) == []


def test_nested_after_a_scalar_disagreement_survives_a_widening_pass():
    frame = pd.DataFrame(
        {"payload": [1, "ground", [1, 2, 3]], "alt_baro": [1025, "ground", 900]}
    )
    mixed = _mixed_object_columns(frame)
    assert mixed == ["alt_baro"]
    widened = _widen_mixed_columns(frame, mixed)
    assert widened["payload"][2] == [1, 2, 3]
