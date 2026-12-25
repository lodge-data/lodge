"""Summary reads preserve projection, window, budget, and route gating behavior."""

import uuid
from datetime import UTC, datetime

import pytest

from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

SUMMARY = {
    "include_history": False,
    "history_summary": {
        "start": "2020-01-01T00:00:00Z",
        "end": "2020-12-31T00:00:00Z",
        "anchor_property": "role",
        "group_by": ["role"],
    },
}


def _read(client, project, ids, **kwargs):
    return client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(id) for id in ids],
            "as_of": "2026-06-01T00:00:00Z",
            "property_names": ["role"],
            "include_history": True,
            **kwargs,
        },
    )


def test_summary_aggregates_only_requested_window_and_never_returns_raw_history(
    admin_client, db_session, project, admin_user
):
    person = _seed_players(db_session, project)["Ada"]
    for month, value in [(1, 5), (2, 10), (3, 20)]:
        insert_entity_timeseries_observation(
            db_session,
            entity=person,
            property_name="points",
            observed_at=datetime(2025, month, 1, tzinfo=UTC),
            value=value,
            value_type="number",
            evidence="Observed outcome",
            actor_id=admin_user.id,
        )
    db_session.commit()
    response = _read(
        admin_client,
        project,
        [person.id],
        include_history=False,
        include_snapshot=False,
        property_names=["points"],
        history_summary={
            "start": "2025-02-01T00:00:00Z",
            "end": "2025-03-01T00:00:00Z",
            "anchor_property": "points",
            "wire_format": "compact",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summaries_complete"] is True
    item = body["items"][0]
    assert item["values"] == []
    assert "histories" not in item
    assert body["summary_format"] == {
        "version": 1,
        "group_by": [],
        "property_names": ["points"],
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
            "2025-02-01T00:00:00+00:00",
            "2025-03-01T00:00:00+00:00",
        ],
    }
    assert item["summaries"] == [[[], 2, [0, 1], [[2, 2, 30.0, 15.0, 10.0, 20.0, 10, 20, []]]]]

    invalid = _read(
        admin_client,
        project,
        [person.id],
        include_history=False,
        include_snapshot=False,
    )
    assert invalid.status_code == 422


def test_columnar_summary_wire_is_opt_in_and_decodes_to_the_compact_values(
    admin_client, db_session, project, admin_user
):
    person = _seed_players(db_session, project)["Ada"]
    for month, value in [(1, 5), (2, 10)]:
        insert_entity_timeseries_observation(
            db_session,
            entity=person,
            property_name="points",
            observed_at=datetime(2025, month, 1, tzinfo=UTC),
            value=value,
            value_type="number",
            evidence="Observed outcome",
            actor_id=admin_user.id,
        )
    db_session.commit()

    def read(wire_format):
        response = _read(
            admin_client,
            project,
            [person.id],
            include_history=False,
            include_snapshot=False,
            property_names=["points"],
            history_summary={
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-01-31T00:00:00Z",
                "anchor_property": "points",
                "value_fields": ["numeric_count", "sum", "first", "last"],
                "wire_format": wire_format,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    columnar = read("columnar")
    assert columnar["summary_format"]["version"] == 3
    assert columnar["summary_format"]["groups"] == [[]]
    # One numeric observation in the window: the cell is the bare number.
    assert columnar["items"][0]["summaries"] == [[None, 0, 1, [0], [5]]]

    compact = read("compact")
    assert compact["summary_format"]["version"] == 1
    assert compact["items"][0]["summaries"] == [[[], 1, [0], [[1, 5.0, 5, 5]]]]


def test_summary_busy_gate_is_at_the_route_and_releases_its_slot(
    admin_client, project, monkeypatch
):
    import uuid
    from threading import BoundedSemaphore

    from backend.api.ontology import entity_batch

    gate = BoundedSemaphore(1)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOTS", gate)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOT_WAIT_SECONDS", 0.05)
    gate.acquire()
    response = _read(admin_client, project, [uuid.uuid4()], **SUMMARY)
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    gate.release()
    for _ in range(2):
        response = _read(admin_client, project, [uuid.uuid4()], **SUMMARY)
        assert response.status_code == 200, response.text


def test_summary_read_waits_for_a_slot_freed_during_its_wait(admin_client, project, monkeypatch):
    import threading
    import uuid
    from threading import BoundedSemaphore

    from backend.api.ontology import entity_batch

    gate = BoundedSemaphore(1)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOTS", gate)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOT_WAIT_SECONDS", 5.0)
    gate.acquire()
    releaser = threading.Timer(0.2, gate.release)
    releaser.start()
    try:
        response = _read(admin_client, project, [uuid.uuid4()], **SUMMARY)
    finally:
        releaser.cancel()
    assert response.status_code == 200, response.text
    assert gate.acquire(blocking=False), "the read released its slot"
    gate.release()


def test_summary_named_windows_allow_one_bounded_multi_year_read(
    admin_client, db_session, project, admin_user
):
    person = _seed_players(db_session, project)["Ada"]
    for year, value in [(2025, 10), (2026, 20)]:
        insert_entity_timeseries_observation(
            db_session,
            entity=person,
            property_name="points",
            observed_at=datetime(year, 1, 15, tzinfo=UTC),
            value=value,
            value_type="number",
            evidence="Observed outcome",
            actor_id=admin_user.id,
        )
    db_session.commit()
    windows = [
        {
            "key": str(year),
            "start": f"{year}-01-01T00:00:00Z",
            "end": f"{year}-03-31T23:59:59Z",
        }
        for year in (2025, 2026)
    ]
    response = _read(
        admin_client,
        project,
        [person.id],
        include_history=False,
        include_snapshot=False,
        property_names=["points"],
        history_summary={
            "start": "2025-01-01T00:00:00Z",
            "end": "2026-03-31T23:59:59Z",
            "anchor_property": "points",
            "wire_format": "compact",
            "windows": windows,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary_format"]["version"] == 2
    assert body["summary_format"]["windows"] == ["2025", "2026"]
    assert [summary[0] for summary in body["items"][0]["summaries"]] == [0, 1]

    windows[1]["end"] = "2027-03-31T23:59:59Z"
    invalid = _read(
        admin_client,
        project,
        [person.id],
        include_history=False,
        include_snapshot=False,
        property_names=["points"],
        history_summary={
            "start": "2025-01-01T00:00:00Z",
            "end": "2026-03-31T23:59:59Z",
            "anchor_property": "points",
            "windows": windows,
        },
    )
    assert invalid.status_code == 422

    windows[1].update(
        start="2025-03-01T00:00:00Z",
        end="2025-06-01T00:00:00Z",
    )
    overlapping = _read(
        admin_client,
        project,
        [person.id],
        include_history=False,
        include_snapshot=False,
        property_names=["points"],
        history_summary={
            "start": "2025-01-01T00:00:00Z",
            "end": "2026-03-31T23:59:59Z",
            "anchor_property": "points",
            "windows": windows,
        },
    )
    assert overlapping.status_code == 422
    assert "non-overlapping" in overlapping.text


def test_summary_named_windows_cannot_bypass_the_cell_budget(admin_client, project):
    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(uuid.uuid4()) for _ in range(500)],
            "as_of": "2032-12-31T00:00:00Z",
            "include_snapshot": False,
            "property_names": [f"value_{index}" for index in range(64)],
            "history_summary": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2032-12-31T00:00:00Z",
                "anchor_property": "value_0",
                "windows": [
                    {
                        "key": str(year),
                        "start": f"{year}-01-01T00:00:00Z",
                        "end": f"{year}-12-31T23:59:59Z",
                    }
                    for year in range(2025, 2033)
                ],
            },
        },
    )

    assert response.status_code == 422
    assert "250000 cell budget" in response.text


def test_summary_reads_beyond_the_waiter_bound_are_refused_at_once(
    admin_client, project, monkeypatch
):
    import time
    import uuid
    from threading import BoundedSemaphore

    from backend.api.ontology import entity_batch

    gate = BoundedSemaphore(1)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOTS", gate)
    monkeypatch.setattr(entity_batch, "_SUMMARY_SLOT_WAIT_SECONDS", 30.0)
    monkeypatch.setattr(entity_batch, "_SUMMARY_MAX_WAITERS", 0)
    gate.acquire()
    try:
        started = time.monotonic()
        response = _read(admin_client, project, [uuid.uuid4()], **SUMMARY)
        waited = time.monotonic() - started
    finally:
        gate.release()
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert waited < 5, "a read beyond the waiter bound must not wait for a slot"
    assert entity_batch._summary_waiters == 0
