"""A narrow cohort read answered from a broader registered shape, against the real tables.

The snapshot and slice stores are real Postgres; Redis is in memory. Each test
publishes a season-wide shape the way the refresh worker does and reads narrower
shapes from it.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import fakeredis
import pytest
import redis
from sqlalchemy import delete
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.summary_projection_partitions import SummaryProjectionPartition
from backend.modules.ontology.timeseries import (
    summary_projection_cache,
    summary_result_cache,
    summary_slices,
)
from backend.modules.ontology.timeseries import summary_subset as subset_module
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import project_value_fields
from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
    write_cached_cohort_summaries,
)
from backend.modules.ontology.timeseries.summary_subset import read_superset_projection
from backend.modules.ontology.timeseries.summary_subset_index import ShapeDescription, index_shape
from backend.tests.support.acting_person import acting_admin as acting_admin

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]

PROPS = ["team", "season", "gender", "points", "assists"]
STORED_FIELDS = ["count", "numeric_count", "sum", "first", "last", "source_ref_ids"]
WINDOW = {
    "key": "2025-26",
    "start": datetime(2025, 8, 1, tzinfo=UTC),
    "end": datetime(2026, 7, 31, tzinfo=UTC),
}
TEAMS = [str(100 + index) for index in range(12)]


def _request(fields: list[str] | None = None) -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=WINDOW["start"],
        end=WINDOW["end"],
        anchor_property="season",
        group_by=["team", "season", "gender"],
        timestamp_mode="bounds",
        include_source_refs=True,
        value_fields=fields,
        windows=[WINDOW],
    )


def _stats(value: Any) -> dict[str, Any]:
    number = isinstance(value, (int, float))
    return {
        "count": 1,
        "numeric_count": 1 if number else 0,
        "sum": float(value) if number else None,
        "mean": float(value) if number else None,
        "min": float(value) if number else None,
        "max": float(value) if number else None,
        "first": value,
        "last": value,
        "source_ref_ids": [str(uuid.uuid5(uuid.NAMESPACE_URL, str(value)))],
    }


def _row(team: str, season: str, gender: str, points: int) -> dict[str, Any]:
    values = {
        "team": team,
        "season": season,
        "gender": gender,
        "points": points,
        "assists": points // 2,
    }
    return {
        "window": "2025-26",
        "group": {"team": team, "season": season, "gender": gender},
        "observation_count": 1,
        "timestamps": ["2025-11-01T00:00:00+00:00"],
        "values": {name: _stats(values[name]) for name in PROPS},
    }


def _owners() -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Forty players over twelve teams; every fifth one also played a second team and gender."""
    owners: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for index in range(40):
        owner = uuid.UUID(int=index + 1)
        team = TEAMS[index % len(TEAMS)]
        rows = [_row(team, "2025-26", "MALE", index)]
        if index % 5 == 0:
            rows.append(_row(TEAMS[(index + 3) % len(TEAMS)], "2025-26", "FEMALE", index + 100))
            rows.append(_row(team, "2024-25", "MALE", index + 200))
        owners[owner] = rows
    return owners


@pytest.fixture
def client(monkeypatch) -> fakeredis.FakeRedis:
    redis_client = fakeredis.FakeRedis()
    monkeypatch.setattr(summary_result_cache, "_client", lambda: redis_client)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: redis_client)
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    return redis_client


def _base(project: Project, revision: str = "r1") -> SummaryCacheContext:
    return SummaryCacheContext(
        f"prefix:{revision}",
        stable_prefix="stable",
        revision=revision,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )


def _shape(
    project: Project,
    filters: dict[str, list[str]],
    *,
    props: list[str] | None = None,
    fields: list[str] | None = None,
) -> ShapeDescription:
    return ShapeDescription(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=None,
        property_names=frozenset(props or PROPS),
        request=_request(fields),
        group_filters=filters,
        shape_dimensions={
            "cohort_entity_type": "person",
            "cohort_group_filters": {name: sorted(values) for name, values in filters.items()},
        },
    )


def _context(project: Project, shape: ShapeDescription, revision: str) -> SummaryCacheContext:
    return context_for_shape(
        _base(project, revision),
        property_names=shape.property_names,
        request=shape.request,
        shape_dimensions=shape.shape_dimensions,
    )


def _publish(
    session: Session,
    client: fakeredis.FakeRedis,
    project: Project,
    shape: ShapeDescription,
    summaries: dict[uuid.UUID, list[dict[str, Any]]],
    *,
    revision: str = "r1",
    sliced: bool = True,
) -> str:
    """Publish and register a shape the way the refresh worker does."""
    context = _context(project, shape, revision)
    write_cached_cohort_summaries(
        context,
        summaries,
        value_fields=shape.request.value_fields,
        request=shape.request,
        session=session,
    )
    if sliced:
        summary_slices.publish_slices(session, context, shape, summaries)
    shape_id = summary_shape_id(str(context.stable_prefix), None)
    index_shape(client, shape_id, shape, ttl_seconds=600)
    return shape_id


def _read(session, project, read: ShapeDescription, revision: str = "r1"):
    return read_superset_projection(session, base=_context(project, read, revision), read=read)


def _expected(
    summaries: dict[uuid.UUID, list[dict[str, Any]]],
    read: ShapeDescription,
    stored_fields: list[str] | None,
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """What the shape's own build keeps for the read, computed row by row."""
    held = {owner: project_value_fields(rows, stored_fields) for owner, rows in summaries.items()}
    result: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for owner, rows in sorted(held.items(), key=lambda item: str(item[0])):
        kept = [
            {
                **row,
                "values": {
                    name: row["values"][name] for name in PROPS if name in read.property_names
                },
            }
            for row in rows
            if all(row["group"].get(name) in values for name, values in read.group_filters.items())
        ]
        if kept:
            result[owner] = project_value_fields(kept, read.request.value_fields)
    return result


def _same(left: dict[uuid.UUID, Any], right: dict[uuid.UUID, Any]) -> bool:
    """Byte-identical once encoded, owners and every key in the same order."""

    def encode(value: dict[uuid.UUID, Any]) -> str:
        return json.dumps([[str(owner), rows] for owner, rows in value.items()])

    return encode(left) == encode(right)


@pytest.mark.parametrize(
    "filters",
    [
        {"season": ["2025-26"], "team": ["103"]},
        {"season": ["2025-26"], "team": ["103", "104", "111"]},
        {"season": ["2025-26"], "team": ["110"], "gender": ["FEMALE"]},
        {"season": ["2025-26"], "team": ["999"]},
    ],
)
def test_a_narrow_read_gets_exactly_the_rows_its_own_build_would_keep(
    db_session, project, client, filters
) -> None:
    summaries = _owners()
    _publish(
        db_session,
        client,
        project,
        _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
        summaries,
    )
    read = _shape(
        project, filters, props=["team", "season", "gender", "points"], fields=["last", "sum"]
    )

    served = _read(db_session, project, read)

    assert served is not None and served.fresh and served.revision == "r1"
    expected = _expected(summaries, read, STORED_FIELDS)
    assert _same(served.summaries, expected)
    assert list(served.summaries) == list(expected)


def test_slices_and_the_whole_snapshot_answer_identically(db_session, project, client) -> None:
    summaries = _owners()
    stored = _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS)
    shape_id = _publish(db_session, client, project, stored, summaries)
    read = _shape(project, {"season": ["2025-26"], "team": ["100", "103"]}, fields=STORED_FIELDS)

    sliced = _read(db_session, project, read)
    db_session.execute(
        delete(SummaryProjectionPartition).where(SummaryProjectionPartition.shape_id == shape_id)
    )
    db_session.commit()
    whole = _read(db_session, project, read)

    assert sliced is not None and whole is not None
    assert sliced.summaries and _same(sliced.summaries, whole.summaries)


def test_a_read_that_names_the_slicing_dimension_never_decodes_the_whole_snapshot(
    db_session, project, client, monkeypatch
) -> None:
    # Durable raw snapshots are system-only; public reads use governed hot slices.
    from backend.tests.support.database_roles import owner_role

    with owner_role(db_session):
        summaries = _owners()
        _publish(
            db_session,
            client,
            project,
            _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
            summaries,
        )
        read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

        def fail(*args, **kwargs):
            raise AssertionError("the slice must answer without reading the snapshot")

        monkeypatch.setattr(subset_module, "read_cached_cohort_projection", fail)
        served = _read(db_session, project, read)
        assert served is not None
        assert _same(served.summaries, _expected(summaries, read, STORED_FIELDS))


def test_a_read_that_leaves_the_slicing_dimension_open_filters_the_whole_snapshot(
    db_session, project, client
) -> None:
    summaries = _owners()
    _publish(
        db_session,
        client,
        project,
        _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
        summaries,
    )
    read = _shape(project, {"season": ["2025-26"], "gender": ["FEMALE"]}, fields=STORED_FIELDS)

    served = _read(db_session, project, read)

    assert served is not None
    assert _same(served.summaries, _expected(summaries, read, STORED_FIELDS))
    assert served.summaries


def test_a_shape_too_small_to_slice_still_serves_from_its_snapshot(
    db_session, project, client, monkeypatch
) -> None:
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 10**9)
    summaries = _owners()
    _publish(
        db_session,
        client,
        project,
        _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
        summaries,
    )
    read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    served = _read(db_session, project, read)

    assert served is not None
    assert _same(served.summaries, _expected(summaries, read, STORED_FIELDS))


def test_a_revision_the_shape_has_not_caught_up_to_is_served_labeled_stale(
    db_session, project, client
) -> None:
    summaries = _owners()
    _publish(
        db_session,
        client,
        project,
        _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
        summaries,
    )
    read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    served = _read(db_session, project, read, revision="r2")

    assert served is not None
    assert (served.fresh, served.revision) == (False, "r1")
    assert _same(served.summaries, _expected(summaries, read, STORED_FIELDS))


def test_slices_older_than_the_snapshot_are_not_trusted(db_session, project, client) -> None:
    summaries = _owners()
    stored = _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS)
    _publish(db_session, client, project, stored, summaries, revision="r1")
    newer = {owner: rows[:1] for owner, rows in summaries.items()}
    _publish(db_session, client, project, stored, newer, revision="r2", sliced=False)
    read = _shape(project, {"season": ["2025-26"], "team": ["100", "103"]}, fields=STORED_FIELDS)

    served = _read(db_session, project, read, revision="r2")

    assert served is not None and served.fresh and served.revision == "r2"
    assert _same(served.summaries, _expected(newer, read, STORED_FIELDS))


def test_republishing_replaces_the_whole_set_of_slices(db_session, project, client) -> None:
    summaries = _owners()
    stored = _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS)
    _publish(db_session, client, project, stored, summaries, revision="r1")
    later = {
        owner: [row for row in rows if row["group"]["team"] != "103"]
        for owner, rows in summaries.items()
    }
    later = {owner: rows for owner, rows in later.items() if rows}
    _publish(db_session, client, project, stored, later, revision="r2")
    read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    served = _read(db_session, project, read, revision="r2")

    assert served is not None and served.summaries == {}


def test_nothing_serves_when_no_registered_shape_has_a_projection(
    db_session, project, client
) -> None:
    stored = _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS)
    index_shape(
        client,
        summary_shape_id(str(_context(project, stored, "r1").stable_prefix), None),
        stored,
        ttl_seconds=60,
    )
    read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    assert _read(db_session, project, read) is None


def test_an_index_entry_that_does_not_describe_its_shape_is_never_served(
    db_session, project, client
) -> None:
    summaries = _owners()
    stored = _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS)
    _publish(db_session, client, project, stored, summaries)
    liar = _shape(project, {"season": ["2025-26"], "gender": ["MALE"]}, fields=STORED_FIELDS)
    real_id = summary_shape_id(str(_context(project, stored, "r1").stable_prefix), None)
    client.flushall()
    index_shape(client, real_id, liar, ttl_seconds=60)
    read = _shape(
        project, {"season": ["2025-26"], "gender": ["MALE"], "team": ["103"]}, fields=STORED_FIELDS
    )

    assert _read(db_session, project, read) is None


def test_another_project_never_reads_a_shape_it_does_not_own(db_session, project, client) -> None:
    summaries = _owners()
    _publish(
        db_session,
        client,
        project,
        _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
        summaries,
    )
    other = SimpleNamespace(id=uuid.uuid4(), tenant_id=project.tenant_id)
    read = _shape(other, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    assert read_superset_projection(db_session, base=_context(other, read, "r1"), read=read) is None


def test_an_unreachable_index_leaves_the_read_to_its_ordinary_path(
    db_session, project, client, monkeypatch
) -> None:
    def unreachable(*args, **kwargs):
        raise redis.ConnectionError("index unreachable")

    monkeypatch.setattr(subset_module, "find_supersets", unreachable)
    read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    assert _read(db_session, project, read) is None


def test_a_shape_whose_tables_fail_is_skipped_not_raised(
    db_session, project, client, monkeypatch, caplog
) -> None:
    from sqlalchemy.exc import OperationalError

    _publish(
        db_session,
        client,
        project,
        _shape(project, {"season": ["2025-26"]}, fields=STORED_FIELDS),
        _owners(),
    )

    def fail(*args, **kwargs):
        raise OperationalError("select", {}, Exception("connection lost"))

    monkeypatch.setattr(subset_module.summary_snapshot_store, "revision_of", fail)
    read = _shape(project, {"season": ["2025-26"], "team": ["103"]}, fields=STORED_FIELDS)

    assert _read(db_session, project, read) is None
    assert "could not serve a read" in caplog.text
