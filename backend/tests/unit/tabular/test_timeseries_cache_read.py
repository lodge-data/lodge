"""Point-in-time reads out of the packed cache."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesPropertyRef,
)
from backend.modules.ontology.timeseries.cache_read import CachedSeries, load_cached_series


def _series(**kw):
    base = dict(
        ref_id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        property_name="points",
        value_type="number",
        observed_at=[datetime(2022, 1, 1), datetime(2023, 1, 1), datetime(2024, 1, 1)],
        values=[10.0, 20.0, 30.0],
    )
    base.update(kw)
    return CachedSeries(**base)


def test_returns_the_latest_observation_at_or_before_the_instant():
    series = _series()
    assert series.at(datetime(2023, 6, 1))[0] == 20.0
    # The boundary belongs to the observation recorded at it, not the one before.
    assert series.at(datetime(2023, 1, 1))[0] == 20.0
    assert series.at(datetime(2030, 1, 1))[0] == 30.0


def test_an_instant_before_the_first_observation_has_no_value():
    """Not the first value: the entity had not been observed yet."""
    value, observed = _series().at(datetime(2019, 1, 1))
    assert value is None and observed is None


def test_an_aware_instant_is_compared_in_the_stored_frame():
    """Arrays are naive UTC; an aware probe must not shift by the server offset.

    Comparing an aware datetime against a naive array raises outright, and
    converting through local time would hide the newest observations for
    anyone west of UTC -- the failure this mirrors on the DuckDB path.
    """
    series = _series()
    aware = datetime(2023, 6, 1, tzinfo=timezone.utc)
    assert series.at(aware)[0] == 20.0


def test_an_empty_series_answers_nothing_rather_than_raising():
    value, observed = _series(observed_at=[], values=[]).at(datetime(2023, 1, 1))
    assert value is None and observed is None


def test_bounds_come_from_the_ends_of_the_array():
    series = _series()
    assert series.first_observed_at == datetime(2022, 1, 1)
    assert series.last_observed_at == datetime(2024, 1, 1)


def test_string_and_boolean_series_read_the_same_way():
    text = _series(value_type="string", values=["Freshman", "Sophomore", "Junior"])
    assert text.at(datetime(2023, 6, 1))[0] == "Sophomore"
    flags = _series(value_type="boolean", values=[True, False, True])
    assert flags.at(datetime(2023, 6, 1))[0] is False


def test_cached_points_keep_ties_sources_and_report_overflow(monkeypatch):
    from types import SimpleNamespace

    from backend.modules.ontology.timeseries import cache_read

    first = _series()
    second = _series(values=[11.0, 21.0, 31.0])
    monkeypatch.setattr(
        cache_read,
        "load_cached_series",
        lambda *_a, **_k: {
            first.ref_id: first,
            second.ref_id: second,
        },
    )
    refs = [SimpleNamespace(id=item.ref_id, value_type=item.value_type) for item in (first, second)]
    points = cache_read.cached_points(
        None,
        refs=refs,
        start=datetime(2022, 1, 1, tzinfo=timezone.utc),
        end=datetime(2024, 1, 1, tzinfo=timezone.utc),
        granularity="raw",
        limit=2,
    )
    assert [point["value"] for point in points] == [10.0, 11.0, 20.0]
    assert [point["source_ref_id"] for point in points[:2]] == [
        str(first.ref_id),
        str(second.ref_id),
    ]


def test_cached_bucket_aggregates_all_observations_before_limiting(monkeypatch):
    from types import SimpleNamespace

    from backend.modules.ontology.timeseries import cache_read

    series = _series(
        observed_at=[datetime(2023, 1, day) for day in (1, 2, 3)], values=[1.0, None, 9.0]
    )
    monkeypatch.setattr(cache_read, "load_cached_series", lambda *_a, **_k: {series.ref_id: series})
    points = cache_read.cached_points(
        None,
        refs=[SimpleNamespace(id=series.ref_id, value_type="number")],
        start=datetime(2023, 1, 1),
        end=datetime(2023, 2, 1),
        granularity="month",
        limit=1,
    )
    assert len(points) == 1
    assert points[0]["value"] == 5.0


def test_partial_cache_falls_back_without_dropping_a_source(monkeypatch):
    from types import SimpleNamespace

    from backend.modules.ontology.timeseries import cache_read

    series = _series()
    monkeypatch.setattr(cache_read, "load_cached_series", lambda *_a, **_k: {series.ref_id: series})
    assert (
        cache_read.cached_points(
            None,
            refs=[SimpleNamespace(id=series.ref_id), SimpleNamespace(id=uuid.uuid4())],
            start=datetime(2022, 1, 1),
            end=datetime(2024, 1, 1),
            granularity="raw",
            limit=10,
        )
        is None
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", uuid.uuid4()),
        ("project_id", uuid.uuid4()),
        ("project_branch_id", uuid.uuid4()),
        ("datatable_id", uuid.uuid4()),
        ("property_name", "different_property"),
        ("timestamp_column", "other_time"),
        ("value_column", "other_value"),
        ("value_type", "string"),
        ("identity_filter", {"playerid": 2}),
        ("identity_filter", {"playerid": True}),
        ("updated_at", utcnow() + timedelta(days=1)),
        (None, None),
    ],
)
def test_equivalent_cache_reuse_requires_same_scope_and_source_query(field, value):
    """A fresh donor must never answer a different source or authorization scope."""
    now = utcnow()
    donor = EntityTimeSeriesPropertyRef(
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        materialization_run_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        property_name="points",
        value_column="points",
        timestamp_column="played_at",
        value_type="number",
        identity_filter={"playerid": 1},
        updated_at=now - timedelta(minutes=1),
    )
    recipient = donor.model_copy(
        update={"id": uuid.uuid4(), "entity_id": uuid.uuid4(), "mapping_id": uuid.uuid4()}
    )
    if field is not None:
        setattr(recipient, field, value)
    row = EntityTimeSeriesCache(
        id=donor.id,
        source_ref_id=uuid.uuid4(),
        entity_id=donor.entity_id,
        mapping_id=donor.mapping_id,
        property_name="points",
        value_type="number",
        observed_at=[datetime(2023, 1, 1)],
        value_number=[3.0],
        updated_at=now,
    )
    results = iter([[row], SimpleNamespace(all=lambda: [])])
    session = SimpleNamespace(execute=lambda _query: next(results))
    loaded = load_cached_series(session, refs=[recipient, donor])
    assert loaded[donor.id].values == [3.0]
    if field is None:
        assert loaded[recipient.id].values == [3.0]
        assert loaded[recipient.id].ref_id == recipient.id
    else:
        assert recipient.id not in loaded


def test_equivalent_cache_reuse_loads_a_donor_not_present_in_requested_refs():
    """A recipient-only read must query the matching cached source, not scan it."""
    now = utcnow()
    recipient = EntityTimeSeriesPropertyRef(
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        materialization_run_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        property_name="points",
        value_column="points",
        timestamp_column="played_at",
        value_type="number",
        identity_filter={"playerid": 1},
        updated_at=now - timedelta(minutes=1),
    )
    donor_source = SimpleNamespace(
        tenant_id=recipient.tenant_id,
        project_id=recipient.project_id,
        project_branch_id=recipient.project_branch_id,
        datatable_id=recipient.datatable_id,
        identity_filter=recipient.identity_filter,
    )
    donor_definition = SimpleNamespace(
        property_name=recipient.property_name,
        timestamp_column=recipient.timestamp_column,
        value_column=recipient.value_column,
        value_type=recipient.value_type,
    )
    row = EntityTimeSeriesCache(
        id=uuid.uuid4(),
        source_ref_id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        property_name="points",
        value_type="number",
        observed_at=[datetime(2023, 1, 1)],
        value_number=[3.0],
        updated_at=now,
    )
    results = iter(
        [
            [],
            SimpleNamespace(all=lambda: [(row, donor_source, donor_definition)]),
        ]
    )
    session = SimpleNamespace(execute=lambda _query: next(results))

    loaded = load_cached_series(session, refs=[recipient])

    assert loaded[recipient.id].values == [3.0]
    assert loaded[recipient.id].ref_id == recipient.id
