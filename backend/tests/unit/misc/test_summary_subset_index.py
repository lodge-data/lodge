"""Which registered cohort shapes may serve a narrower read, and how they are found."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import fakeredis
import pytest

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_subset_index import (
    ShapeDescription,
    entry_serves,
    find_supersets,
    index_shape,
    unindex_shape,
)

PROJECT = uuid.uuid4()
PROPS = ["team", "season", "gender", "points", "assists"]
ALL_FIELDS = ["count", "numeric_count", "sum", "first", "last"]


def _request(**overrides: Any) -> HistorySummaryRequest:
    window = {
        "key": "2025-26",
        "start": datetime(2025, 8, 1, tzinfo=UTC),
        "end": datetime(2026, 7, 31, tzinfo=UTC),
    }
    fields: dict[str, Any] = {
        "start": window["start"],
        "end": window["end"],
        "anchor_property": "season",
        "group_by": ["team", "season", "gender"],
        "timestamp_mode": "bounds",
        "include_source_refs": True,
        "value_fields": ALL_FIELDS,
        "windows": [window],
    }
    fields.update(overrides)
    return HistorySummaryRequest(**fields)


def _shape(
    filters: dict[str, list[str]],
    *,
    props: list[str] | None = None,
    request: HistorySummaryRequest | None = None,
    project: uuid.UUID = PROJECT,
    dimensions: dict[str, Any] | None = None,
) -> ShapeDescription:
    return ShapeDescription(
        tenant_id=None,
        project_id=project,
        branch_id=None,
        property_names=frozenset(props or PROPS),
        request=request or _request(),
        group_filters=filters,
        # The cohort read records its own group filters in the shape dimensions.
        shape_dimensions=dimensions
        or {"cohort_entity_type": "person", "cohort_group_filters": filters},
    )


@pytest.fixture
def client() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis()


def _register(client, shape: ShapeDescription) -> str:
    shape_id = uuid.uuid4().hex
    index_shape(client, shape_id, shape, ttl_seconds=60)
    return shape_id


def _serves(stored: ShapeDescription, read: ShapeDescription) -> bool:
    return entry_serves(stored.entry, filters=read.group_filters, read=read)


def test_a_shape_serves_a_read_that_only_adds_restrictions_to_dimensions_it_groups_by() -> None:
    stored = _shape({"season": ["2025-26"]})

    assert _serves(stored, _shape({"season": ["2025-26"], "team": ["7"]}))


def test_a_shape_serves_a_read_that_narrows_the_values_it_already_filters() -> None:
    stored = _shape({"team": ["1", "2", "3"]})

    assert _serves(stored, _shape({"team": ["2"]}))


def test_a_shape_does_not_serve_a_read_that_asks_for_values_it_never_held() -> None:
    stored = _shape({"team": ["1", "2"]})

    assert not _serves(stored, _shape({"team": ["2", "9"]}))


def test_a_shape_does_not_serve_a_read_that_leaves_one_of_its_dimensions_open() -> None:
    stored = _shape({"season": ["2025-26"], "gender": ["MALE"]})

    assert not _serves(stored, _shape({"season": ["2025-26"], "team": ["7"]}))


def test_a_shape_does_not_serve_a_read_with_properties_it_never_aggregated() -> None:
    stored = _shape({"season": ["2025-26"]}, props=["team", "season", "points"])

    assert not _serves(stored, _shape({"team": ["7"]}, props=PROPS))


def test_a_read_may_use_fewer_properties_if_it_keeps_the_anchor_and_every_grouping_property() -> (
    None
):
    stored = _shape({"season": ["2025-26"]})

    narrowed = {"season": ["2025-26"], "team": ["7"]}
    assert _serves(stored, _shape(narrowed, props=["team", "season", "gender", "points"]))
    assert not _serves(stored, _shape(narrowed, props=["team", "season", "points"]))
    assert not _serves(stored, _shape(narrowed, props=["team", "gender", "points"]))


@pytest.mark.parametrize(
    ("stored_fields", "read_fields", "expected"),
    [
        (ALL_FIELDS, ["sum", "last"], True),
        (ALL_FIELDS, ALL_FIELDS, True),
        (["sum"], ["sum", "last"], False),
        (None, ["last"], True),
        (None, None, True),
        (ALL_FIELDS, None, False),
    ],
)
def test_value_fields_must_be_held_by_the_serving_shape(
    stored_fields, read_fields, expected
) -> None:
    stored = _shape({"season": ["2025-26"]}, request=_request(value_fields=stored_fields))
    read = _shape(
        {"season": ["2025-26"], "team": ["7"]}, request=_request(value_fields=read_fields)
    )

    assert _serves(stored, read) is expected


@pytest.mark.parametrize(
    "different",
    [
        {"group_by": ["team", "season"]},
        {"anchor_property": "team"},
        {"timestamp_mode": "none"},
        {"include_source_refs": False},
        {"start": datetime(2024, 8, 1, tzinfo=UTC)},
        {
            "windows": [
                {
                    "key": "other",
                    "start": datetime(2025, 8, 1, tzinfo=UTC),
                    "end": datetime(2026, 7, 31, tzinfo=UTC),
                }
            ]
        },
        {"projection": {"measures": ["entity_count"]}},
    ],
)
def test_shapes_that_differ_in_how_rows_are_built_never_share_a_family(different) -> None:
    stored = _shape({"season": ["2025-26"]})
    read = _shape({"team": ["7"]}, request=_request(**different))

    assert stored.family != read.family or read.family is None


def test_shapes_of_other_projects_entity_types_and_property_filters_are_other_families() -> None:
    base = _shape({})

    assert base.family == _shape({"team": ["7"]}).family
    assert base.family != _shape({}, project=uuid.uuid4()).family
    assert base.family != _shape({}, dimensions={"cohort_entity_type": "team"}).family
    assert (
        base.family
        != _shape(
            {},
            dimensions={
                "cohort_entity_type": "person",
                "cohort_property_filters": [{"key": "league", "op": "eq", "values": ["a"]}],
            },
        ).family
    )


def test_lookup_finds_the_narrowest_shape_first(client) -> None:
    broad = _register(client, _shape({}))
    season = _register(client, _shape({"season": ["2025-26"]}))
    season_gender = _register(client, _shape({"season": ["2025-26"], "gender": ["MALE"]}))
    _register(client, _shape({"season": ["2024-25"]}))

    read = _shape({"season": ["2025-26"], "gender": ["MALE"], "team": ["7"]})
    found = [shape_id for shape_id, _ in find_supersets(client, read, exclude_shape_id="none")]

    assert found == [season_gender, season, broad]


def test_lookup_never_returns_the_read_s_own_shape(client) -> None:
    own = _register(client, _shape({"team": ["7"]}))

    assert find_supersets(client, _shape({"team": ["7"]}), exclude_shape_id=own) == []


def test_lookup_ignores_other_families_and_aggregate_projections(client) -> None:
    _register(client, _shape({}, project=uuid.uuid4()))
    _register(client, _shape({}, request=_request(projection={"measures": ["entity_count"]})))

    assert find_supersets(client, _shape({"team": ["7"]}), exclude_shape_id="none") == []
    projection_read = _shape(
        {"team": ["7"]}, request=_request(projection={"measures": ["entity_count"]})
    )
    assert find_supersets(client, projection_read, exclude_shape_id="none") == []


def test_a_read_without_filters_is_never_served_from_another_shape(client) -> None:
    _register(client, _shape({}))

    assert find_supersets(client, _shape({}), exclude_shape_id="none") == []


def test_lookup_reads_one_bucket_per_subset_of_the_read_s_filter_dimensions_not_the_registry(
    client,
) -> None:
    for team in range(200):
        _register(client, _shape({"team": [str(team)]}))
    reads: list[str] = []
    original = client.pipeline

    def counting_pipeline(*args, **kwargs):
        pipeline = original(*args, **kwargs)
        hgetall = pipeline.hgetall
        pipeline.hgetall = lambda key: (reads.append(key), hgetall(key))[1]
        return pipeline

    client.pipeline = counting_pipeline

    find_supersets(client, _shape({"team": ["7"], "season": ["2025-26"]}), exclude_shape_id="x")

    assert len(reads) == 4


def test_unindexing_removes_the_shape_from_lookups(client) -> None:
    stored = _shape({"season": ["2025-26"]})
    shape_id = _register(client, stored)

    unindex_shape(client, shape_id, stored)

    assert (
        find_supersets(client, _shape({"team": ["7"], "season": ["2025-26"]}), exclude_shape_id="x")
        == []
    )
