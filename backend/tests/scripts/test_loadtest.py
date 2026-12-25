"""The load-test tool measures what it claims to: latency, failures by reason, paging."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import random
import sys
from pathlib import Path

import httpx
import pytest


def _load_package():
    """Import scripts/loadtest under its own name.

    ``backend/tests/scripts`` shadows the repository's ``scripts`` namespace on
    the test path, so the tool is loaded from its directory instead.
    """
    root = Path(__file__).resolve().parents[3] / "scripts" / "loadtest"
    spec = importlib.util.spec_from_file_location(
        "lodge_loadtest", root / "__init__.py", submodule_search_locations=[str(root)]
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["lodge_loadtest"] = module
    spec.loader.exec_module(module)


_load_package()

from lodge_loadtest.__main__ import authenticate, main, require_local_origin  # noqa: E402
from lodge_loadtest.engine import StepResult, VirtualUser, detail_of, run_step  # noqa: E402
from lodge_loadtest.report import step_report  # noqa: E402
from lodge_loadtest.scenario import Auth, ScenarioError, expand, load_scenario, render  # noqa: E402
from lodge_loadtest.seed_values import link_index, static_value  # noqa: E402
from lodge_loadtest.stats import Sample, percentile, summarize  # noqa: E402

SCENARIO = """
name: unit
vars:
  project_id: p1
  items: [a, b]
  ids: {range: [10, 13]}
auth: {mode: none}
headers: {X-Scope: "${project_id}"}
think_ms: [0, 0]
session:
  - flow: browse
flows:
  browse:
    steps:
      - request:
          name: find
          path: /find
          query: {project_id: "${project_id}"}
          extract: {found: items.0.id}
          nonempty: [items]
      - parallel:
          - name: detail
            path: /detail/${found}
            foreach: {item: "${items}"}
            query: {which: "${item}"}
          - name: listing
            method: POST
            path: /listing
            json: {cohort: {cursor: null}}
            pager:
              kind: cursor
              max_pages: 5
              more: [has_more]
              cursor_response: [next_cursor]
              cursor_request: cohort.cursor
"""


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"])
def test_load_runner_accepts_local_origins(url):
    require_local_origin(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://192.0.2.5",
        "http://127.0.0.1.example.com",
        "ftp://127.0.0.1",
        "http://user@127.0.0.1",
    ],
)
def test_load_runner_refuses_remote_or_ambiguous_origins(url):
    with pytest.raises(ScenarioError, match="local loopback"):
        require_local_origin(url)


def test_cli_rejects_remote_before_constructing_a_client(tmp_path, monkeypatch, capsys):
    def no_client(*_args, **_kwargs):
        pytest.fail("remote target reached the HTTP client")

    monkeypatch.setattr(httpx, "AsyncClient", no_client)
    assert main(["--scenario", str(write(tmp_path)), "--base-url", "https://example.com"]) == 2
    assert "local loopback" in capsys.readouterr().err


def test_scenario_cannot_send_to_another_origin(tmp_path):
    scenario = load_scenario(write(tmp_path, SCENARIO.replace("path: /find", "path: https://example.com/find")))
    calls = []
    result = StepResult(vus=1)

    async def play():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_handler(calls)), base_url="http://127.0.0.1"
        ) as client:
            user = VirtualUser(
                scenario, client, {}, random.Random(1), max_parallel=1, think_scale=0, result=result
            )
            await user.run_flow(scenario.flows["browse"])

    asyncio.run(play())
    assert all(call.url.host == "127.0.0.1" for call in calls)
    assert result.samples[0].error == "unsafe_origin"


def test_login_cannot_send_credentials_to_another_origin():
    calls = []

    async def login():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_handler(calls)), base_url="http://127.0.0.1"
        ) as client:
            with pytest.raises(ScenarioError, match="selected origin"):
                await authenticate(
                    Auth(
                        mode="login",
                        login_path="https://example.com/login",
                        email_env="E",
                        password_env="P",
                    ),
                    client,
                    {"E": "user", "P": "password"},
                )

    asyncio.run(login())
    assert not calls


def write(tmp_path: Path, text: str = SCENARIO) -> Path:
    path = tmp_path / "scenario.yaml"
    path.write_text(text)
    return path


def test_percentile_interpolates_and_handles_empty():
    values = [10.0, 20.0, 30.0, 40.0]
    assert percentile([], 0.5) == 0.0
    assert percentile([5.0], 0.99) == 5.0
    assert percentile(values, 0.5) == 25.0
    assert percentile(values, 1.0) == 40.0


def test_summary_reports_latency_of_successes_and_groups_failures_by_reason():
    samples = [
        Sample("a", 0.100, 200, None, None, 10),
        Sample("a", 0.300, 200, None, None, 10),
        Sample("a", 0.002, 503, "http", "Time-series summaries are busy; retry shortly.", 5),
        Sample("a", 0.002, 503, "http", "Time-series summaries are busy; retry shortly.", 5),
        Sample("a", 30.0, None, "ReadTimeout", None, 0),
    ]

    summary = summarize(samples, wall_s=10.0)

    assert summary["requests"] == 5
    assert summary["failed"] == 3
    assert summary["p50_ms"] == pytest.approx(200.0)
    assert summary["throughput_rps"] == pytest.approx(0.5)
    assert summary["failures"] == {
        "503 Time-series summaries are busy; retry shortly.": 2,
        "transport ReadTimeout": 1,
    }


def test_render_keeps_the_type_of_a_whole_reference_and_resolves_dotted_paths():
    context = {"ids": [1, 2], "season": {"key": "2025-26"}}

    assert render("${ids}", context) == [1, 2]
    assert render("window-${season.key}", context) == "window-2025-26"
    assert render({"a": ["${season.key}"]}, context) == {"a": ["2025-26"]}
    with pytest.raises(ScenarioError, match="not defined"):
        render("${missing}", context)


def test_scenario_rejects_unknown_flows_and_missing_environment(tmp_path):
    with pytest.raises(ScenarioError, match="unknown flow"):
        load_scenario(write(tmp_path, SCENARIO.replace("- flow: browse", "- flow: nope")))
    with pytest.raises(ScenarioError, match="needs environment variable"):
        load_scenario(
            write(tmp_path, SCENARIO.replace("project_id: p1", "project_id: {env: ABSENT_VAR}")),
            environ={},
        )


def test_foreach_expands_to_the_cartesian_product(tmp_path):
    scenario = load_scenario(write(tmp_path))
    detail = scenario.flows["browse"].steps[1].requests[0]

    contexts = expand(detail, {"items": ["a", "b"]})

    assert [c["item"] for c in contexts] == ["a", "b"]


def test_detail_prefers_the_servers_reason_and_falls_back_to_the_first_line():
    json_refusal = httpx.Response(429, json={"detail": {"code": "concurrency_exhausted"}})
    html_refusal = httpx.Response(503, text="<html>\nbusy\n</html>")

    assert detail_of(json_refusal) == "concurrency_exhausted"
    assert detail_of(html_refusal) == "<html>"


def _handler(calls: list[httpx.Request]):
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if path == "/find":
            return httpx.Response(200, json={"items": [{"id": "e1"}]})
        if path.startswith("/detail/"):
            if request.url.params["which"] == "b":
                return httpx.Response(503, json={"detail": "busy"}, headers={"Retry-After": "1"})
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        cursor = body["cohort"]["cursor"]
        if cursor is None:
            return httpx.Response(200, json={"has_more": True, "next_cursor": "c2"})
        return httpx.Response(200, json={"has_more": False, "next_cursor": None})

    return handle


def test_a_user_replays_the_journey_pages_by_cursor_and_records_each_refusal(tmp_path):
    scenario = load_scenario(write(tmp_path))
    calls: list[httpx.Request] = []
    result = StepResult(vus=1)

    async def play() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_handler(calls)), base_url="http://api.test"
        ) as client:
            user = VirtualUser(
                scenario,
                client,
                {},
                random.Random(1),
                max_parallel=4,
                think_scale=0,
                result=result,
            )
            await user.run_flow(scenario.flows["browse"])

    asyncio.run(play())

    by_endpoint = {
        name: [s for s in result.samples if s.endpoint == name]
        for name in ("find", "detail", "listing")
    }
    assert len(by_endpoint["listing"]) == 2, "the cursor pager fetches until has_more is false"
    assert [s.status for s in by_endpoint["detail"]] == [200, 503]
    refused = [s for s in by_endpoint["detail"] if not s.ok][0]
    assert refused.failure_key == "503 busy"
    assert all(call.headers["x-scope"] == "p1" for call in calls)
    assert [f.ok for f in result.flows] == [False]


def test_an_empty_result_is_a_failure_even_when_the_status_is_ok(tmp_path):
    scenario = load_scenario(write(tmp_path))
    result = StepResult(vus=1)

    def empty(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": []})

    async def play() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(empty), base_url="http://api.test"
        ) as client:
            user = VirtualUser(
                scenario,
                client,
                {},
                random.Random(1),
                max_parallel=4,
                think_scale=0,
                result=result,
            )
            await user.run_flow(scenario.flows["browse"])

    asyncio.run(play())

    keys = {s.endpoint: s.failure_key for s in result.samples}
    assert keys["find"] == "200 empty_result: nothing at 'items'"
    assert "detail" not in keys, "a request missing its input is skipped, not sent with a hole"


def test_run_step_drives_the_requested_number_of_users_and_reports_per_endpoint(tmp_path):
    scenario = load_scenario(write(tmp_path))
    calls: list[httpx.Request] = []

    async def play() -> StepResult:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_handler(calls)), base_url="http://api.test"
        ) as client:
            return await run_step(
                scenario,
                client,
                [{}],
                vus=3,
                duration_s=0.2,
                max_parallel=4,
                think_scale=0,
                seed=1,
            )

    result = asyncio.run(play())
    report = step_report(result)

    assert report["vus"] == 3
    assert set(report["endpoints"]) == {"find", "detail", "listing"}
    assert report["overall"]["failures"] == {"503 busy": report["endpoints"]["detail"]["failed"]}
    assert report["flows"]["browse"]["count"] >= 3


def test_static_values_are_a_pure_function_of_position():
    assert static_value({"sequence": 100}, 5, 10) == 105
    assert static_value({"template": "P{i}"}, 0, 10) == "P1"
    assert static_value({"cycle": ["x", "y"]}, 3, 10) == "y"
    first, last = ["A", "B"], ["X", "Y", "Z"]
    names = [static_value({"name_from": {"first": first, "last": last}}, i, 6) for i in range(6)]
    assert names == ["A X", "B X", "A Y", "B Y", "A Z", "B Z"]
    assert link_index({"link": {"group_size": 12}}, 25, 100) == 2
