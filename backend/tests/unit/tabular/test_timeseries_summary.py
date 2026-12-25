import pytest

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest, summarize_histories
from backend.modules.ontology.timeseries.summary_wire import encode_summary_items


def point(day, value):
    return {"timestamp": f"2025-11-{day:02d}T00:00:00Z", "value": value}


def request():
    return HistorySummaryRequest(
        start="2025-11-01T00:00:00Z",
        end="2025-11-30T00:00:00Z",
        anchor_property="appearance",
        group_by=["organization"],
    )


def test_grouped_totals_preserve_membership_changes_and_missing_denominators():
    rows = summarize_histories(
        {
            "appearance": [point(1, 1), point(2, 1), point(3, 1)],
            "organization": [point(1, "A"), point(2, "A"), point(3, "B")],
            "minutes": [point(1, 10), point(2, 30), point(3, 15)],
            "efficiency": [point(1, 0.5), point(2, None), point(3, 0.8)],
        },
        request(),
    )
    assert len(rows) == 2
    first, second = rows
    assert first["group"] == {"organization": "A"}
    assert first["observation_count"] == 2
    assert first["values"]["minutes"]["sum"] == 40
    assert first["values"]["efficiency"]["mean"] == 0.5
    assert first["values"]["efficiency"]["numeric_count"] == 1
    assert second["values"]["minutes"]["sum"] == 15


def test_hidden_group_or_anchor_cannot_leak_counts():
    assert summarize_histories({"appearance": [point(1, 1)]}, request()) == []
    assert summarize_histories({"organization": [point(1, "A")]}, request()) == []


def test_nonfinite_values_and_unanchored_observations_are_not_measurements():
    result = summarize_histories(
        {
            "appearance": [point(1, 1)],
            "organization": [point(1, "A"), point(2, "A")],
            "minutes": [point(1, float("nan")), point(2, 100)],
        },
        request(),
    )[0]
    assert result["observation_count"] == 1
    assert result["values"]["minutes"]["sum"] is None
    assert result["values"]["minutes"]["last"] is None


def test_overflow_is_explicit_instead_of_an_invalid_json_number():
    with pytest.raises(ValueError, match="finite number range"):
        summarize_histories(
            {
                "appearance": [point(1, 1), point(2, 1)],
                "organization": [point(1, "A"), point(2, "A")],
                "minutes": [point(1, 1e308), point(2, 1e308)],
            },
            request(),
        )


def test_summary_preserves_source_references_and_handles_policy_masks():
    histories = {
        "appearance": [point(1, 1)],
        "organization": [point(1, "A")],
        "minutes": [{**point(1, 10), "source_ref_id": "source-1"}],
    }
    result = summarize_histories(histories, request())
    assert result[0]["values"]["minutes"]["source_ref_ids"] == ["source-1"]
    assert summarize_histories({**histories, "organization": "[REDACTED]"}, request()) == []


def test_summary_can_return_only_timestamp_bounds_without_source_references():
    compact = request().model_copy(
        update={"timestamp_mode": "bounds", "include_source_refs": False}
    )
    result = summarize_histories(
        {
            "appearance": [point(1, 1), point(2, 1), point(3, 1)],
            "organization": [point(1, "A"), point(2, "A"), point(3, "A")],
            "minutes": [
                {**point(1, 10), "source_ref_id": "source-1"},
                {**point(2, 20), "source_ref_id": "source-1"},
                {**point(3, 30), "source_ref_id": "source-1"},
            ],
        },
        compact,
    )[0]
    assert result["timestamps"] == [
        "2025-11-01T00:00:00+00:00",
        "2025-11-03T00:00:00+00:00",
    ]
    assert result["values"]["minutes"]["source_ref_ids"] == []


def test_group_values_preserve_types_instead_of_collapsing_equal_text():
    result = summarize_histories(
        {
            "appearance": [point(1, 1), point(2, 1), point(3, 1)],
            "organization": [point(1, 1), point(2, "1"), point(3, True)],
        },
        request(),
    )
    assert len(result) == 3
    assert [type(row["group"]["organization"]) for row in result] == [int, str, bool]


def test_named_windows_partition_one_history_without_changing_groups():
    multi = HistorySummaryRequest(
        start="2025-11-01T00:00:00Z",
        end="2025-11-30T00:00:00Z",
        anchor_property="appearance",
        group_by=["organization"],
        windows=[
            {"key": "early", "start": "2025-11-01T00:00:00Z", "end": "2025-11-02T23:59:59Z"},
            {"key": "late", "start": "2025-11-03T00:00:00Z", "end": "2025-11-30T00:00:00Z"},
        ],
    )
    result = summarize_histories(
        {
            "appearance": [point(1, 1), point(2, 1), point(3, 1)],
            "organization": [point(1, "A"), point(2, "A"), point(3, "A")],
            "minutes": [point(1, 10), point(2, 20), point(3, 40)],
        },
        multi,
    )
    assert [(row["window"], row["values"]["minutes"]["sum"]) for row in result] == [
        ("early", 30.0),
        ("late", 40.0),
    ]


def test_named_window_keys_must_be_unique():
    with pytest.raises(ValueError, match="keys must be unique"):
        HistorySummaryRequest(
            start="2025-11-01T00:00:00Z",
            end="2025-11-30T00:00:00Z",
            anchor_property="appearance",
            windows=[
                {"key": "same", "start": "2025-11-01T00:00:00Z", "end": "2025-11-02T00:00:00Z"},
                {"key": "same", "start": "2025-11-03T00:00:00Z", "end": "2025-11-04T00:00:00Z"},
            ],
        )


def test_compact_summary_wire_is_lossless_and_deduplicates_timestamps():
    summaries = summarize_histories(
        {
            "appearance": [point(1, 1), point(2, 1)],
            "organization": [point(1, "A"), point(2, "A")],
            "minutes": [point(1, 10), point(2, 20)],
        },
        request(),
    )
    item = {"entity_id": "player-1", "summaries": summaries}

    unchanged, schema = encode_summary_items(
        [item], property_names=["appearance", "organization", "minutes"], request=request()
    )
    assert unchanged == [item]
    assert schema is None

    compact, schema = encode_summary_items(
        [item],
        property_names=["appearance", "organization", "minutes"],
        request=request().model_copy(update={"wire_format": "compact"}),
    )
    assert schema == {
        "version": 1,
        "group_by": ["organization"],
        "property_names": ["appearance", "organization", "minutes"],
        "value_fields": [
            "count",
            "numeric_count",
            "sum",
            "mean",
            "min",
            "max",
            "first",
            "last",
            "source_ref_ids",
        ],
        "timestamps": [
            "2025-11-01T00:00:00+00:00",
            "2025-11-02T00:00:00+00:00",
        ],
    }
    assert compact == [
        {
            "entity_id": "player-1",
            "summaries": [
                [
                    ["A"],
                    2,
                    [0, 1],
                    [
                        [2, 2, 2.0, 1.0, 1.0, 1.0, 1, 1, []],
                        [2, 0, None, None, None, None, "A", "A", []],
                        [2, 2, 30.0, 15.0, 10.0, 20.0, 10, 20, []],
                    ],
                ]
            ],
        }
    ]


def test_summary_wire_projects_only_requested_value_fields():
    summaries = summarize_histories(
        {
            "appearance": [point(1, 1), point(2, 1)],
            "organization": [point(1, "A"), point(2, "A")],
            "minutes": [point(1, 10), point(2, 20)],
        },
        request(),
    )
    item = {"entity_id": "player-1", "summaries": summaries}
    projected_request = request().model_copy(
        update={"value_fields": ["numeric_count", "sum", "last"]}
    )

    objects, schema = encode_summary_items(
        [item],
        property_names=["appearance", "organization", "minutes"],
        request=projected_request,
    )
    assert schema is None
    assert objects[0]["summaries"][0]["values"]["minutes"] == {
        "numeric_count": 2,
        "sum": 30.0,
        "last": 20,
    }

    compact, schema = encode_summary_items(
        [item],
        property_names=["appearance", "organization", "minutes"],
        request=projected_request.model_copy(update={"wire_format": "compact"}),
    )
    assert schema is not None
    assert schema["value_fields"] == ["numeric_count", "sum", "last"]
    assert compact[0]["summaries"][0][3][2] == [2, 30.0, 20]


def test_compact_summary_wire_encodes_named_window_once():
    multi = HistorySummaryRequest(
        start="2025-11-01T00:00:00Z",
        end="2025-11-30T00:00:00Z",
        anchor_property="appearance",
        group_by=["organization"],
        wire_format="compact",
        windows=[
            {"key": "november", "start": "2025-11-01T00:00:00Z", "end": "2025-11-30T00:00:00Z"}
        ],
    )
    summaries = summarize_histories(
        {
            "appearance": [point(1, 1)],
            "organization": [point(1, "A")],
            "minutes": [point(1, 10)],
        },
        multi,
    )
    compact, schema = encode_summary_items(
        [{"entity_id": "player-1", "summaries": summaries}],
        property_names=["appearance", "organization", "minutes"],
        request=multi,
    )
    assert schema is not None
    assert schema["version"] == 2
    assert schema["windows"] == ["november"]
    assert compact[0]["summaries"][0][0] == 0
