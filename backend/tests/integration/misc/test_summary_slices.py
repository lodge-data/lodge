"""Per-value slices of a summary snapshot: when they exist, how they converge, how they go."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import fakeredis
import pytest

from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.timeseries import (
    summary_partition_store,
    summary_projection_cache,
    summary_result_cache,
    summary_slices,
    summary_snapshot_store,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import decode_payload
from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    write_cached_cohort_summaries,
)
from backend.modules.ontology.timeseries.summary_subset_index import ShapeDescription
from backend.modules.permissions import add_member
from backend.tests.support.database_fixtures import FIXTURE_READER_ID
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


@pytest.fixture
def project(db_session, project):
    """The fixture reader must have the same project access as a real reader."""
    with owner_role(db_session):
        add_member(
            db_session,
            project_id=project.id,
            user_id=FIXTURE_READER_ID,
            role="viewer",
            tenant_id=project.tenant_id,
        )
    with tenant_scope(project.tenant_id):
        yield project


def _request() -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=datetime(2025, 8, 1, tzinfo=UTC),
        end=datetime(2026, 7, 31, tzinfo=UTC),
        anchor_property="season",
        group_by=["team", "season"],
        value_fields=["last"],
    )


def _summaries(teams: int = 6) -> dict[uuid.UUID, list[dict[str, Any]]]:
    return {
        uuid.UUID(int=index + 1): [
            {
                "group": {"team": str(index % teams), "season": "2025-26"},
                "observation_count": 1,
                "timestamps": [],
                "values": {
                    "points": {"count": 1, "sum": 1.0, "last": index},
                    "season": {"count": 1, "sum": None, "last": "2025-26"},
                },
            }
        ]
        for index in range(30)
    }


def _shape(project, filters=None) -> ShapeDescription:
    return ShapeDescription(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=None,
        property_names=frozenset({"team", "season", "points"}),
        request=_request(),
        group_filters=filters or {"season": ["2025-26"]},
        shape_dimensions={"cohort_entity_type": "person"},
    )


def _context(project, revision: str = "r1") -> SummaryCacheContext:
    return SummaryCacheContext(
        f"prefix:{revision}",
        stable_prefix="stable",
        revision=revision,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )


@pytest.fixture(autouse=True)
def redis_client(monkeypatch) -> fakeredis.FakeRedis:
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: client)
    return client


def test_the_slicing_dimension_is_the_first_grouping_the_shapes_filters_leave_open() -> None:
    assert summary_slices.partition_dimension(["team", "season", "gender"], ["season"]) == "team"
    assert summary_slices.partition_dimension(["season", "team"], ["season"]) == "team"
    assert summary_slices.partition_dimension(["team"], ["team"]) is None


def test_a_shape_with_too_many_values_to_slice_is_left_whole(monkeypatch) -> None:
    monkeypatch.setattr(summary_slices, "PARTITION_MAX_VALUES", 3)

    assert summary_slices.build_slices(_summaries(teams=6), "team") is None
    assert summary_slices.build_slices(_summaries(teams=3), "team") is not None


def test_each_slice_holds_its_values_rows_in_the_order_the_shape_holds_them() -> None:
    summaries = {
        uuid.UUID(int=1): [
            {"group": {"team": "a"}, "values": {}},
            {"group": {"team": "b"}, "values": {}},
            {"group": {"team": "a"}, "values": {}},
        ]
    }

    slices = summary_slices.build_slices(summaries, "team")

    assert slices is not None
    assert [(owner, position) for owner, position, _ in decode_payload(slices['"a"'])] == [
        (str(uuid.UUID(int=1)), 0),
        (str(uuid.UUID(int=1)), 2),
    ]


def test_a_large_shape_is_sliced_and_a_small_one_records_that_it_is_not(
    db_session, project, monkeypatch
) -> None:
    context = _context(project)
    shape_id = summary_shape_id("stable", None)

    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 10**9)
    summary_slices.publish_slices(db_session, context, _shape(project), _summaries())
    small = summary_partition_store.load(db_session, shape_id, ['"1"'])
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    summary_slices.publish_slices(db_session, context, _shape(project), _summaries())
    large = summary_partition_store.load(db_session, shape_id, ['"1"', '"nope"'])

    assert small is not None and (small.dimension, small.payloads) == ("", {})
    assert large is not None and large.dimension == "team"
    assert list(large.payloads) == ['"1"']


def test_slices_hold_the_rows_cut_to_the_shapes_value_fields(
    db_session, project, monkeypatch
) -> None:
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    summary_slices.publish_slices(db_session, _context(project), _shape(project), _summaries())

    sliced = summary_partition_store.load(db_session, summary_shape_id("stable", None), ['"0"'])

    assert sliced is not None
    _, _, row = decode_payload(sliced.payloads['"0"'])[0]
    assert row["values"]["points"] == {"last": 0}


def test_ensure_slices_converges_a_snapshot_built_before_slicing_and_then_leaves_it_alone(
    db_session, project, monkeypatch
) -> None:
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    context, shape = _context(project), _shape(project)
    write_cached_cohort_summaries(
        context, _summaries(), value_fields=["last"], request=_request(), session=db_session
    )
    shape_id = summary_shape_id("stable", None)
    assert summary_partition_store.load(db_session, shape_id, []) is None

    summary_slices.ensure_slices(db_session, context, shape)
    first = summary_partition_store.load(db_session, shape_id, ['"0"'])
    calls: list[int] = []
    monkeypatch.setattr(summary_slices, "publish_slices", lambda *a, **k: calls.append(1))
    summary_slices.ensure_slices(db_session, context, shape)

    assert first is not None and (first.dimension, first.revision) == ("team", "r1")
    assert calls == []


def test_ensure_slices_does_not_slice_a_stale_snapshot(db_session, project, monkeypatch) -> None:
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    write_cached_cohort_summaries(
        _context(project, "r1"),
        _summaries(),
        value_fields=["last"],
        request=_request(),
        session=db_session,
    )

    summary_slices.ensure_slices(db_session, _context(project, "r2"), _shape(project))

    assert summary_partition_store.load(db_session, summary_shape_id("stable", None), []) is None


def test_slices_are_collected_with_their_snapshot(db_session, project, monkeypatch) -> None:
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    context = _context(project)
    write_cached_cohort_summaries(
        context, _summaries(), value_fields=["last"], request=_request(), session=db_session
    )
    summary_slices.publish_slices(db_session, context, _shape(project), _summaries())
    shape_id = summary_shape_id("stable", None)

    summary_snapshot_store.delete_shape(db_session, shape_id)

    assert summary_partition_store.load(db_session, shape_id, ['"0"']) is None


def test_a_failed_slice_publish_is_logged_and_never_raised(
    db_session, project, monkeypatch, caplog
) -> None:
    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)

    def fail(*args, **kwargs):
        raise OperationalError("insert", {}, Exception("disk full"))

    monkeypatch.setattr(summary_partition_store, "replace", fail)

    summary_slices.publish_slices(db_session, _context(project), _shape(project), _summaries())

    assert "could not be published" in caplog.text


def test_a_failed_slice_check_is_logged_and_nothing_is_published(
    db_session, project, monkeypatch, caplog
) -> None:
    from sqlalchemy.exc import OperationalError

    published: list[int] = []
    write_cached_cohort_summaries(
        _context(project),
        _summaries(),
        value_fields=["last"],
        request=_request(),
        session=db_session,
    )

    def fail(*args, **kwargs):
        raise OperationalError("select", {}, Exception("connection lost"))

    monkeypatch.setattr(summary_partition_store, "revision_of", fail)
    monkeypatch.setattr(summary_slices, "publish_slices", lambda *a, **k: published.append(1))

    summary_slices.ensure_slices(db_session, _context(project), _shape(project))

    assert published == []
    assert "could not be checked" in caplog.text
