"""The mixed raw-summary fixtures are genuine alternatives in the canonical API."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((Path(__file__).parent / "fixtures/sdk-timeseries-summaries.json").read_text())


@pytest.mark.parametrize(
    "summaries",
    [
        [FIXTURE["TimeseriesSummary"]],
        [FIXTURE["TimeseriesSummary"] | {"values": None, "window": None}],
        [FIXTURE["compact_summary"]],
        [FIXTURE["TimeseriesSummary"], FIXTURE["compact_summary"]],
        None,
    ],
)
def test_mixed_summaries_match_the_canonical_declared_response(summaries):
    spec = json.loads((ROOT / "docs/public-openapi.json").read_text())
    validator = Draft202012Validator(
        {
            "$ref": "#/components/schemas/TimeseriesSnapshotItem/properties/summaries",
            "components": spec["components"],
        }
    )
    validator.validate(summaries)
