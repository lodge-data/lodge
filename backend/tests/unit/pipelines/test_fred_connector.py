"""Tests for the FRED connector source."""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.connectors.sources.fred import (
    FREDConfigError,
    FREDSource,
    _parse_value,
    _row_from_observation,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.tests.unit.pipelines.fred_connector_test_helpers import _config, _metadata

pytestmark = pytest.mark.unit


# -----------------------------------------------------------------------------
# Registry + spec
# -----------------------------------------------------------------------------


def test_fred_is_registered() -> None:
    assert SourceRegistry.get("fred") is FREDSource


def test_spec_requires_series_ids_and_api_key() -> None:
    spec = FREDSource.spec()

    assert spec.connector_type == "fred"
    assert spec.config_schema["required"] == ["series_ids"]
    assert spec.credentials_schema["required"] == ["api_key"]


def test_spec_marks_api_key_as_secret() -> None:
    spec = FREDSource.spec()
    api_key_schema = spec.credentials_schema["properties"]["api_key"]

    assert api_key_schema.get("x-lodge-secret") is True
    assert api_key_schema.get("format") == "password"


def test_preview_output_kinds_is_tables() -> None:
    assert FREDSource.preview_output_kinds({}) == ("tables",)


def test_predict_table_names_honors_custom_output_table_name() -> None:
    assert FREDSource.predict_table_names({"output_table_name": "macro"}) == ["macro"]
    assert FREDSource.predict_table_names({}) == ["fred_observations"]


# -----------------------------------------------------------------------------
# Construction / config validation
# -----------------------------------------------------------------------------


def test_construction_succeeds_with_valid_config() -> None:
    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP", "UNRATE"]},
    )

    assert source._series_ids == ["GDP", "UNRATE"]
    assert source._output_table_name == "fred_observations"


def test_construction_dedupes_series_ids_preserving_order() -> None:
    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP", "UNRATE", "GDP", "CPIAUCSL"]},
    )

    assert source._series_ids == ["GDP", "UNRATE", "CPIAUCSL"]


def test_rejects_missing_api_key() -> None:
    with pytest.raises(FREDConfigError, match="api_key"):
        FREDSource(credentials={}, config=_config())


def test_rejects_blank_api_key() -> None:
    with pytest.raises(FREDConfigError, match="api_key"):
        FREDSource(credentials={"api_key": "   "}, config=_config())


@pytest.mark.parametrize("bad_value", [None, [], "GDP", [42], [{"id": "GDP"}]])
def test_rejects_malformed_series_ids(bad_value: Any) -> None:
    with pytest.raises(FREDConfigError):
        FREDSource(
            credentials={"api_key": "demo"},
            config={"series_ids": bad_value},
        )


@pytest.mark.parametrize("bad_id", ["GDP-FOO", "GDP.X", "GDP/X", "GDP X"])
def test_rejects_invalid_series_id_format(bad_id: str) -> None:
    with pytest.raises(FREDConfigError):
        FREDSource(
            credentials={"api_key": "demo"},
            config={"series_ids": [bad_id]},
        )


def test_empty_string_series_ids_are_silently_dropped() -> None:
    """Operators sometimes paste lists with trailing newlines; silently
    dropping empty entries is friendlier than rejecting the whole list."""

    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP", "", "  ", "UNRATE"]},
    )

    assert source._series_ids == ["GDP", "UNRATE"]


def test_rejects_too_many_series_ids() -> None:
    with pytest.raises(FREDConfigError, match="max"):
        FREDSource(
            credentials={"api_key": "demo"},
            config={"series_ids": [f"S{i}" for i in range(60)]},
        )


def test_accepts_valid_observation_start() -> None:
    source = FREDSource(
        credentials={"api_key": "demo"},
        config={"series_ids": ["GDP"], "observation_start": "2020-01-01"},
    )

    assert source._observation_start == "2020-01-01"


def test_rejects_malformed_observation_start() -> None:
    with pytest.raises(FREDConfigError, match="observation_start"):
        FREDSource(
            credentials={"api_key": "demo"},
            config={"series_ids": ["GDP"], "observation_start": "01/01/2020"},
        )


@pytest.mark.parametrize("bad", [0, 4, 121, True, "30"])
def test_rejects_out_of_range_request_timeout(bad: Any) -> None:
    with pytest.raises(FREDConfigError, match="request_timeout_seconds"):
        FREDSource(
            credentials={"api_key": "demo"},
            config=_config(request_timeout_seconds=bad),
        )


def test_repr_does_not_leak_api_key() -> None:
    source = FREDSource(
        credentials={"api_key": "super-secret-key-do-not-render"},
        config=_config(),
    )

    assert "super-secret-key-do-not-render" not in repr(source)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def test_parse_value_returns_float_for_numeric_string() -> None:
    assert _parse_value("3.14") == pytest.approx(3.14)


def test_parse_value_returns_none_for_fred_missing_marker() -> None:
    assert _parse_value(".") is None


def test_parse_value_returns_none_for_blank_and_null() -> None:
    assert _parse_value("") is None
    assert _parse_value(None) is None


def test_parse_value_rejects_non_numeric_strings() -> None:
    assert _parse_value("abc") is None


def test_parse_value_rejects_nan_and_inf() -> None:
    assert _parse_value("nan") is None
    assert _parse_value("inf") is None


def test_row_from_observation_populates_expected_columns() -> None:
    metadata = _metadata()["seriess"][0]
    observation = {
        "realtime_start": "2026-05-19",
        "realtime_end": "2026-05-19",
        "date": "2024-01-01",
        "value": "27000.0",
    }

    row = _row_from_observation(
        series_id="GDP",
        observation=observation,
        metadata=metadata,
        synced_at="2026-05-19T12:00:00+00:00",
    )

    assert row["series_id"] == "GDP"
    assert row["date"] == "2024-01-01"
    assert row["value"] == pytest.approx(27000.0)
    assert row["series_title"] == "Gross Domestic Product"
    assert row["units"] == "Billions of Dollars"
    assert row["frequency"] == "Quarterly"
    assert row["synced_at"] == "2026-05-19T12:00:00+00:00"
