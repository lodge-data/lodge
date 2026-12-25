"""Timing aggregates are browser-supplied, so the shape, the bounds, and the
failure behaviour of the store are all part of the contract."""

from __future__ import annotations

import copy
import re
import time
import uuid
from pathlib import Path

import pytest
import redis as redis_lib

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.app_workspaces import runtime_timings as timings
from backend.modules.app_workspaces.runtime_diagnostics import read_report, store_report
from backend.modules.app_workspaces.runtime_timing_report import (
    HISTOGRAM_BOUNDS_MS,
    HISTOGRAM_LEN,
    TimingPayloadError,
    normalize_payload,
    percentile,
)
from backend.modules.app_workspaces.runtime_timings import (
    BUCKET_SECONDS,
    read_timings,
    store_timings,
)

NOW = 1_800_000_000.0
ID_ROUTE = "GET /ontology/entities/:id"


def hist(**buckets: int) -> list[int]:
    values = [0] * HISTOGRAM_LEN
    for index, count in buckets.items():
        values[int(index.removeprefix("b"))] = count
    return values


def route(count: int = 4, **overrides: object) -> dict:
    return {
        "count": count,
        "errors": 0,
        "throttled": 0,
        "retried": 0,
        "bytes": 1_000,
        "wall_ms": hist(b3=count),
        "wall_max_ms": 38,
        "server_count": count,
        "server_ms": hist(b2=count),
        "server_max_ms": 19,
        **overrides,
    }


def report(**overrides: object) -> dict:
    return {
        "reports": 1,
        "routes": {ID_ROUTE: route()},
        "screens": {
            "Roster": {"count": 1, "max_ms": 900, "hist": hist(b8=1), "last": [900]},
        },
        "vitals": {
            "first_render": {"count": 1, "max_ms": 300, "hist": hist(b6=1)},
            "long_task_ms": 120,
            "long_task_count": 2,
        },
        **overrides,
    }


def test_histogram_bounds_match_the_browser_host() -> None:
    source = (
        Path(__file__).resolve().parents[4]
        / "frontend/src/modules/app-workspace/appTimingHistogram.ts"
    )
    match = re.search(r"HISTOGRAM_BOUNDS_MS\s*=\s*\[([^\]]+)\]", source.read_text())
    assert match, "the browser host must define the same histogram bounds"
    assert (
        tuple(int(item) for item in match.group(1).split(",") if item.strip())
        == HISTOGRAM_BOUNDS_MS
    )


def test_accepts_a_well_formed_report() -> None:
    normalized = normalize_payload(report())
    assert normalized["routes"][ID_ROUTE]["count"] == 4
    assert normalized["screens"]["Roster"]["last"] == [900]


@pytest.mark.parametrize(
    "bad_route",
    [
        "GET /ontology/entities/a0000105-0000-4000-9000-000000000105",
        "GET /ontology/entities?id=7",
        "GET /projects/12345678901/ontology",
        "DELETE /ontology/entities/:id",
        "GET /Ontology/Entities",
        "GET /" + "a" * 200,
        "ontology/entities",
    ],
)
def test_rejects_routes_that_could_carry_an_identifier_or_query(bad_route: str) -> None:
    with pytest.raises(TimingPayloadError):
        normalize_payload(report(routes={bad_route: route()}))


@pytest.mark.parametrize(
    "bad_name",
    [
        "Roster a0000105-0000-4000-9000-000000000105",
        "athlete 123456789",
        "<script>",
        "",
        "x" * 49,
    ],
)
def test_rejects_screen_names_that_are_not_plain_labels(bad_name: str) -> None:
    screens = {bad_name: {"count": 1, "max_ms": 1, "hist": hist(b0=1), "last": [1]}}
    with pytest.raises(TimingPayloadError):
        normalize_payload(report(screens=screens))


def test_rejects_unknown_fields_anywhere() -> None:
    for payload in (
        {**report(), "user_id": "u-1"},
        report(routes={"GET /ontology/entities": {**route(), "query": "q=ada"}}),
        report(vitals={"cookie": "x"}),
    ):
        with pytest.raises(TimingPayloadError):
            normalize_payload(payload)


def test_rejects_malformed_numbers_and_histograms() -> None:
    with pytest.raises(TimingPayloadError):
        normalize_payload(report(routes={"GET /ontology/entities": route(count=-1)}))
    with pytest.raises(TimingPayloadError):
        normalize_payload(report(routes={"GET /ontology/entities": route(count="3")}))
    with pytest.raises(TimingPayloadError):
        normalize_payload(report(routes={"GET /ontology/entities": route(wall_ms=[1, 2, 3])}))


def test_rejects_too_many_routes() -> None:
    routes = {f"GET /r/{'a' * (i // 26 + 1)}{chr(97 + i % 26)}": route() for i in range(200)}
    with pytest.raises(TimingPayloadError):
        normalize_payload(report(routes=routes))


def test_percentiles_are_bucket_upper_bounds_capped_by_the_max() -> None:
    assert percentile([0] * HISTOGRAM_LEN, 0.5, 0) is None
    values = hist(b0=50, b3=45, b6=5)
    assert percentile(values, 0.5, 400) == HISTOGRAM_BOUNDS_MS[0]
    assert percentile(values, 0.95, 400) == HISTOGRAM_BOUNDS_MS[3]
    assert percentile(values, 1.0, 250) == 250, "never report above the observed max"
    assert percentile(hist(b14=2), 0.5, 90_000) == 90_000


def test_store_merges_reports_in_one_bucket_and_summarizes(redis_client) -> None:
    workspace_id = uuid.uuid4()
    assert store_timings(workspace_id, report(), now=NOW)
    assert store_timings(
        workspace_id,
        report(
            routes={
                ID_ROUTE: route(count=6, errors=1, wall_max_ms=600),
                "GET /network/graph": route(count=1),
            },
            screens={"Roster": {"count": 1, "max_ms": 50, "hist": hist(b3=1), "last": [50]}},
        ),
        now=NOW + 30,
    )

    result = read_timings(workspace_id, now=NOW + 60)
    assert result is not None
    day = result["windows"]["last_24h"]
    by_route = {row["route"]: row for row in day["routes"]}
    assert by_route[ID_ROUTE]["count"] == 10
    assert by_route[ID_ROUTE]["errors"] == 1
    assert by_route[ID_ROUTE]["wall_max_ms"] == 600
    assert by_route[ID_ROUTE]["bytes"] == 2_000
    assert day["reports"] == 2
    assert day["screens"][0]["screen"] == "Roster"
    assert day["screens"][0]["last_ms"] == [900, 50]
    assert day["vitals"]["first_render"]["count"] == 2
    assert day["vitals"]["long_task_ms"] == 240
    assert [row["requests"] for row in result["series"]] == [11]
    assert len(redis_client.hkeys(timings._key(workspace_id))) == 3


def test_windows_exclude_buckets_older_than_their_span(redis_client) -> None:
    workspace_id = uuid.uuid4()
    store_timings(workspace_id, report(), now=NOW)

    result = read_timings(workspace_id, now=NOW + 2 * 60 * 60)
    assert result["windows"]["last_15m"]["routes"] == []
    assert result["windows"]["last_1h"]["routes"] == []
    assert result["windows"]["last_24h"]["routes"][0]["count"] == 4


def test_expired_buckets_are_pruned_and_release_their_budget(redis_client) -> None:
    workspace_id = uuid.uuid4()
    store_timings(workspace_id, report(), now=NOW)
    key = timings._key(workspace_id)
    old_total = int(redis_client.hget(key, "_bytes"))

    next_day = NOW + timings.WINDOW_SECONDS + 2 * BUCKET_SECONDS
    assert store_timings(workspace_id, report(), now=next_day)

    fields = {field.decode() for field in redis_client.hkeys(key)}
    assert fields == {f"b:{int(next_day // BUCKET_SECONDS) * BUCKET_SECONDS}", "marks", "_bytes"}
    assert int(redis_client.hget(key, "_bytes")) <= old_total + 200


def test_key_has_a_ttl_and_the_hash_stays_inside_its_budget(redis_client, monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    store_timings(workspace_id, report(), now=NOW)
    key = timings._key(workspace_id)
    assert 0 < redis_client.ttl(key) <= timings.KEY_TTL_SECONDS

    monkeypatch.setattr(timings, "MAX_WORKSPACE_BYTES", 1_500)
    wrote = [
        store_timings(workspace_id, report(), now=NOW + BUCKET_SECONDS * (i + 1)) for i in range(10)
    ]
    assert not all(wrote), "writes past the budget must be skipped"
    assert int(redis_client.hget(key, "_bytes")) <= 1_500


def test_an_oversized_bucket_is_skipped_not_truncated(redis_client, monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    monkeypatch.setattr(timings, "MAX_BUCKET_BYTES", 300)
    assert not store_timings(workspace_id, report(), now=NOW)
    assert read_timings(workspace_id, now=NOW) is None


def test_redis_errors_drop_the_sample_instead_of_failing(monkeypatch) -> None:
    class Broken:
        def pipeline(self):
            raise redis_lib.ConnectionError("down")

        def hgetall(self, _key):
            raise redis_lib.ConnectionError("down")

    monkeypatch.setattr("backend.core.clients.redis.get_redis", lambda: Broken())
    assert store_timings(uuid.uuid4(), report(), now=NOW) is False
    assert read_timings(uuid.uuid4()) is None


def test_write_contention_gives_up_after_bounded_attempts(redis_client, monkeypatch) -> None:
    calls = {"count": 0}

    def always_contended(*_args, **_kwargs):
        calls["count"] += 1
        raise redis_lib.WatchError()

    monkeypatch.setattr(timings, "_write_once", always_contended)
    assert store_timings(uuid.uuid4(), report(), now=NOW) is False
    assert calls["count"] == timings._WRITE_ATTEMPTS


def test_invalid_reports_raise_for_the_caller_to_reject(redis_client) -> None:
    with pytest.raises(TimingPayloadError):
        store_timings(uuid.uuid4(), {"routes": {"GET /x/a0000105-0000-4000-9000-000000000105": {}}})


def test_branches_do_not_share_a_slot(redis_client) -> None:
    workspace_id = uuid.uuid4()
    store_timings(workspace_id, report(), now=NOW)
    with selected_branch_scope(uuid.uuid4()):
        assert read_timings(workspace_id, now=NOW) is None


def test_read_report_carries_timings_only_when_a_report_exists(redis_client) -> None:
    workspace_id = uuid.uuid4()
    store_timings(workspace_id, report(), now=time.time())
    assert read_report(workspace_id) is None, "timings alone must not invent a report"

    store_report(workspace_id, {"build_status": "ready"})
    full = read_report(workspace_id)
    assert full["build_status"] == "ready"
    assert full["timings"]["windows"]["last_24h"]["routes"][0]["count"] == 4
    assert "series" not in full["timings"]
    assert "timings" not in read_report(workspace_id, include_timings=False)


def test_normalizing_does_not_mutate_its_input() -> None:
    payload = report()
    before = copy.deepcopy(payload)
    normalize_payload(payload)
    assert payload == before
