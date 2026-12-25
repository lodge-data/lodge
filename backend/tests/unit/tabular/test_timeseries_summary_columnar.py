"""The columnar summary wire (version 3) decodes to exactly the object wire."""

import gc
import json
import math
from typing import Any

import pytest

from backend.core.utils.gc_pause import gc_paused
from backend.modules.ontology.timeseries.summary import (
    HistorySummaryRequest,
    summarize_histories,
)
from backend.modules.ontology.timeseries.summary_wire import (
    SUMMARY_VALUE_FIELDS,
    encode_summary_items,
)

PROPERTIES = ["season", "team", "pts", "label", "flag", "big", "neg_zero", "rare"]


def point(day: int, value: Any) -> dict[str, Any]:
    return {"timestamp": f"2025-11-{day:02d}T00:00:00Z", "value": value}


def request(**updates: Any) -> HistorySummaryRequest:
    return HistorySummaryRequest(
        **{
            "start": "2025-11-01T00:00:00Z",
            "end": "2025-11-30T00:00:00Z",
            "anchor_property": "season",
            "group_by": ["team"],
            "timestamp_mode": "bounds",
            "include_source_refs": False,
            "wire_format": "columnar",
            **updates,
        }
    )


def decode_columnar(item: dict[str, Any], schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Reference decoder: the contract the SDK implements."""
    assert schema["version"] == 3
    fields = schema["value_fields"]

    def expand(cell: Any) -> dict[str, Any] | None:
        if cell is None:
            return None
        if isinstance(cell, list):
            return dict(zip(fields, cell, strict=True))
        if isinstance(cell, (str, bool)):
            return {
                field: (
                    1
                    if field == "count"
                    else 0
                    if field == "numeric_count"
                    else []
                    if field == "source_ref_ids"
                    else cell
                    if field in ("first", "last")
                    else None
                )
                for field in fields
            }
        return {
            field: (
                1
                if field in ("count", "numeric_count")
                else []
                if field == "source_ref_ids"
                else cell
            )
            for field in fields
        }

    result = []
    for window, group, observations, stamps, cells in item["summaries"]:
        values = {
            name: expand(cell)
            for name, cell in zip(schema["property_names"], cells, strict=True)
            if cell is not None
        }
        result.append(
            {
                **({"window": schema["windows"][window]} if window is not None else {}),
                "group": dict(zip(schema["group_by"], schema["groups"][group], strict=True)),
                "observation_count": observations,
                "timestamps": [schema["timestamps"][index] for index in stamps],
                "values": values,
            }
        )
    return result


def project(summaries: list[dict[str, Any]], fields: list[str]) -> list[dict[str, Any]]:
    return [
        {
            **summary,
            "values": {
                name: {field: stats[field] for field in fields}
                for name, stats in summary["values"].items()
            },
        }
        for summary in summaries
    ]


def histories(count: int) -> dict[str, list[dict[str, Any]]]:
    days = range(1, count + 1)
    return {
        "season": [point(day, "2025-26") for day in days],
        "team": [point(day, "A") for day in days],
        "pts": [point(day, 10 + day) for day in days],
        "label": [point(day, "G") for day in days],
        "flag": [point(day, True) for day in days],
        "big": [point(day, 2**60 + 1) for day in days],
        "neg_zero": [point(day, -0.0) for day in days],
        "rare": [point(1, 7.0)],
    }


@pytest.mark.parametrize("observations", [1, 3])
@pytest.mark.parametrize(
    "fields",
    [
        list(SUMMARY_VALUE_FIELDS),
        ["numeric_count", "sum", "first", "last"],
        ["count"],
        ["sum", "mean", "min", "max"],
        ["first", "last", "source_ref_ids"],
        ["numeric_count"],
    ],
)
def test_columnar_decodes_to_the_object_wire(observations, fields):
    req = request(value_fields=fields)
    summaries = summarize_histories(histories(observations), req)
    assert summaries
    item = {"entity_id": "e1", "summaries": summaries}

    encoded, schema = encode_summary_items([item], property_names=PROPERTIES, request=req)

    assert schema is not None
    # Round-trip through JSON: this is what crosses the wire.
    wire = json.loads(json.dumps(encoded[0]))
    assert decode_columnar(wire, json.loads(json.dumps(schema))) == project(summaries, fields)


def test_single_observation_numeric_cells_are_bare_numbers():
    req = request(value_fields=["numeric_count", "sum", "first", "last"])
    summaries = summarize_histories(histories(1), req)
    encoded, schema = encode_summary_items(
        [{"entity_id": "e1", "summaries": summaries}], property_names=PROPERTIES, request=req
    )
    assert schema is not None
    cells = dict(zip(schema["property_names"], encoded[0]["summaries"][0][4], strict=True))
    assert cells["pts"] == 11 and type(cells["pts"]) is int
    assert cells["rare"] == 7
    # One non-numeric observation is the bare string or boolean.
    assert cells["label"] == "G"
    assert cells["flag"] is True
    # An integer beyond 2**53 and negative zero stay exact.
    assert cells["big"] == [1, float(2**60), 2**60 + 1, 2**60 + 1]
    # sum is fsum() of one value, so it is -0.0 or 0.0; either way the signed
    # zero of `first` must survive, as an exact array or a signed bare number.
    decoded = decode_columnar(json.loads(json.dumps(encoded[0])), json.loads(json.dumps(schema)))[
        0
    ]["values"]["neg_zero"]
    assert math.copysign(1.0, decoded["first"]) == -1.0
    assert math.copysign(1.0, decoded["last"]) == -1.0


def test_multi_observation_cells_keep_their_stats():
    req = request(value_fields=["numeric_count", "sum", "first", "last"])
    summaries = summarize_histories(histories(3), req)
    encoded, schema = encode_summary_items(
        [{"entity_id": "e1", "summaries": summaries}], property_names=PROPERTIES, request=req
    )
    assert schema is not None
    cells = dict(zip(schema["property_names"], encoded[0]["summaries"][0][4], strict=True))
    assert cells["pts"] == [3, 36.0, 11, 13]
    assert cells["rare"] == 7
    # count is not requested, so three identical strings expand to the same
    # requested fields as one: numeric_count 0, no sum, first and last "G".
    assert cells["label"] == "G"


def test_columnar_dictionary_encodes_groups_and_windows_and_is_smaller():
    windows = [{"key": "w", "start": "2025-11-01T00:00:00Z", "end": "2025-11-30T00:00:00Z"}]
    numeric = [f"stat_{index}" for index in range(40)]
    properties = ["season", "team", *numeric]
    fields = ["numeric_count", "sum", "first", "last"]
    req = request(value_fields=fields, windows=windows)
    compact_req = request(value_fields=fields, windows=windows, wire_format="compact")
    items = []
    for index in range(50):
        summaries = summarize_histories(
            {
                "season": [point(1, "2025-26")],
                "team": [point(1, "A")],
                **{name: [point(1, index + 0.25 * i)] for i, name in enumerate(numeric)},
            },
            req,
        )
        items.append({"entity_id": f"e{index}", "summaries": summaries})

    columnar, schema = encode_summary_items(items, property_names=properties, request=req)
    compact, compact_schema = encode_summary_items(
        items, property_names=properties, request=compact_req
    )

    assert schema is not None and compact_schema is not None
    assert schema["groups"] == [["A"]]
    assert schema["windows"] == ["w"]
    assert columnar[0]["summaries"][0][:3] == [0, 0, 1]
    assert len(json.dumps(columnar)) < len(json.dumps(compact)) * 0.4
    assert compact_schema["version"] == 2 and "groups" not in compact_schema


def test_compact_wire_is_unchanged_for_existing_clients():
    req = request(wire_format="compact", value_fields=["numeric_count", "sum"])
    summaries = summarize_histories(histories(1), req)
    encoded, schema = encode_summary_items(
        [{"entity_id": "e1", "summaries": summaries}], property_names=PROPERTIES, request=req
    )
    assert schema is not None and schema["version"] == 1
    assert isinstance(encoded[0]["summaries"][0][3][2], list)


def test_named_window_without_key_is_rejected():
    req = request(
        windows=[{"key": "w", "start": "2025-11-01T00:00:00Z", "end": "2025-11-30T00:00:00Z"}]
    )
    summary = {"group": {"team": "A"}, "observation_count": 1, "timestamps": [], "values": {}}
    with pytest.raises(ValueError, match="window key"):
        encode_summary_items(
            [{"entity_id": "e1", "summaries": [summary]}],
            property_names=PROPERTIES,
            request=req,
        )


def test_gc_pause_is_shared_and_restored():
    assert gc.isenabled()
    with gc_paused():
        assert not gc.isenabled()
        with gc_paused():
            assert not gc.isenabled()
        assert not gc.isenabled()
    assert gc.isenabled()


def test_gc_pause_respects_a_collector_that_was_already_off():
    gc.disable()
    try:
        with gc_paused():
            assert not gc.isenabled()
        assert not gc.isenabled()
    finally:
        gc.enable()
