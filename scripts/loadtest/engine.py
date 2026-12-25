"""Closed-loop virtual users that replay a scenario against a running Lodge API."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from .scenario import (
    Flow,
    Pager,
    RequestSpec,
    Scenario,
    ScenarioError,
    SessionItem,
    expand,
    json_path,
    render,
)
from .stats import Sample

_DETAIL_LIMIT = 160


def require_same_origin(client: httpx.AsyncClient, path: str) -> None:
    """Keep scenario-supplied request and login URLs on the selected origin."""
    try:
        target = client.build_request("GET", path).url
    except (httpx.InvalidURL, ValueError) as exc:
        raise ScenarioError("scenario request has an invalid URL") from exc
    base = client.base_url
    if (target.scheme, target.host, target.port) != (base.scheme, base.host, base.port):
        raise ScenarioError("scenario request must stay on the selected origin")


@dataclass(frozen=True)
class FlowSample:
    """How long a whole user journey took, and whether every request in it succeeded."""

    flow: str
    duration_s: float
    ok: bool


@dataclass
class StepResult:
    vus: int
    wall_s: float = 0.0
    samples: list[Sample] = field(default_factory=list)
    flows: list[FlowSample] = field(default_factory=list)


def detail_of(response: httpx.Response) -> str:
    """The server's stated reason for a refusal, in one line.

    JSON bodies use ``detail`` (a string, or an object with ``code``/``message``).
    Anything else, such as an nginx error page, is shown as its first line.
    """
    try:
        body = response.json()
    except ValueError:
        text = response.text.strip().splitlines()
        return (text[0] if text else "")[:_DETAIL_LIMIT]
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        detail = detail.get("code") or detail.get("message") or str(detail)
    elif isinstance(detail, list):
        detail = "validation error"
    return str(detail if detail is not None else "")[:_DETAIL_LIMIT]


def set_path(document: Any, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    current = document
    for part in parts[:-1]:
        current = current[part]
    current[parts[-1]] = value


def _query(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = "true" if value else "false"
        elif isinstance(value, list):
            out[key] = [str(v) for v in value]
        else:
            out[key] = value
    return out


def _first_present(document: Any, paths: tuple[str, ...]) -> Any:
    for path in paths:
        value = json_path(document, path)
        if value is not None:
            return value
    return None


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, (list, dict, str)) and len(value) == 0)


class VirtualUser:
    def __init__(
        self,
        scenario: Scenario,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        rng: random.Random,
        *,
        max_parallel: int,
        think_scale: float,
        result: StepResult,
    ) -> None:
        self.scenario = scenario
        self.client = client
        self.headers = headers
        self.rng = rng
        self.gate = asyncio.Semaphore(max_parallel)
        self.think_scale = think_scale
        self.result = result

    async def run_visit(self, deadline: float) -> None:
        for item in self.scenario.session:
            for _ in range(self.rng.randint(*item.times)):
                if time.perf_counter() >= deadline:
                    return
                await self.run_flow(self.scenario.flows[self._pick(item)])
                await self._think()

    def _pick(self, item: SessionItem) -> str:
        if item.flow:
            return item.flow
        names = [name for name, _ in item.choose]
        weights = [weight for _, weight in item.choose]
        return self.rng.choices(names, weights=weights, k=1)[0]

    async def _think(self) -> None:
        low, high = self.scenario.think_ms
        delay = self.rng.uniform(low, high) / 1000 * self.think_scale
        if delay > 0:
            await asyncio.sleep(delay)

    async def run_flow(self, flow: Flow) -> None:
        started = time.perf_counter()
        context: dict[str, Any] = dict(self.scenario.variables)
        for variable, source in flow.bind.items():
            context[variable] = self.rng.choice(self.scenario.variables[source])
        ok = True
        try:
            for step in flow.steps:
                ok = await self._run_step(step.parallel, step.requests, context) and ok
        except ScenarioError:
            # A value an earlier request should have produced is missing, so the
            # rest of the journey cannot run. The earlier failure is already recorded.
            ok = False
        self.result.flows.append(FlowSample(flow.name, time.perf_counter() - started, ok))

    async def _run_step(
        self, parallel: bool, requests: tuple[RequestSpec, ...], context: dict[str, Any]
    ) -> bool:
        jobs = [(spec, ctx) for spec in requests for ctx in expand(spec, context)]
        if parallel:
            outcomes = await asyncio.gather(*(self._gated(spec, ctx) for spec, ctx in jobs))
        else:
            outcomes = [await self.run_request(spec, ctx) for spec, ctx in jobs]
        ok = True
        for success, extracted in outcomes:
            ok = ok and success
            context.update(extracted)
        return ok

    async def _gated(self, spec: RequestSpec, ctx: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        async with self.gate:
            return await self.run_request(spec, ctx)

    async def run_request(
        self, spec: RequestSpec, context: dict[str, Any]
    ) -> tuple[bool, dict[str, Any]]:
        try:
            path = render(spec.path, context)
            query = _query(render(spec.query, context))
            body = render(spec.json, context)
        except ScenarioError:
            # An earlier request in this journey failed to produce a value this one
            # needs. That failure is already recorded; sending a request with a hole
            # in it would only add a second, misleading one.
            return False, {}
        pager = spec.pager
        pages = pager.max_pages if pager else 1
        extracted: dict[str, Any] = {}
        all_ok = True
        for page in range(pages):
            if pager and pager.kind == "offset":
                query[pager.offset_query or "offset"] = page * pager.step
            response, sample = await self._send(spec, path, query, body, context)
            if page == 0 and response is not None and sample.ok:
                try:
                    extracted = self._extract(spec, response)
                except ScenarioError as exc:
                    sample = replace(sample, error="extract_failed", detail=str(exc))
            self.result.samples.append(sample)
            all_ok = all_ok and sample.ok
            if response is None or not sample.ok or not pager:
                break
            if not self._advance(pager, response, body):
                break
        return all_ok, extracted

    def _extract(self, spec: RequestSpec, response: httpx.Response) -> dict[str, Any]:
        if not spec.extract:
            return {}
        document = response.json()
        out = {}
        for variable, path in spec.extract.items():
            value = json_path(document, path)
            if value is None:
                raise ScenarioError(f"{spec.name}: response has nothing at '{path}'")
            out[variable] = value
        return out

    def _advance(self, pager: Pager, response: httpx.Response, body: Any) -> bool:
        """Prepare the next page in place; False when the result is exhausted."""
        document = response.json()
        if pager.more_paths and not _first_present(document, pager.more_paths):
            return False
        if pager.kind == "offset":
            return True
        cursor = _first_present(document, pager.cursor_response_paths)
        if not cursor or body is None or pager.cursor_request_path is None:
            return False
        set_path(body, pager.cursor_request_path, cursor)
        return True

    async def _send(
        self,
        spec: RequestSpec,
        path: str,
        query: dict[str, Any],
        body: Any,
        context: dict[str, Any],
    ) -> tuple[httpx.Response | None, Sample]:
        try:
            require_same_origin(self.client, path)
        except ScenarioError as exc:
            return None, Sample(spec.name, 0.0, None, "unsafe_origin", str(exc), 0)
        headers = {
            **render(self.scenario.headers, context),
            **self.headers,
            **render(spec.headers, context),
        }
        started = time.perf_counter()
        try:
            response = await self.client.request(
                spec.method, path, params=query, json=body, headers=headers
            )
        except httpx.HTTPError as exc:
            sample = Sample(
                spec.name, time.perf_counter() - started, None, type(exc).__name__, None, 0
            )
            return None, sample
        elapsed = time.perf_counter() - started
        size = len(response.content)
        if response.status_code not in spec.expect:
            return response, Sample(
                spec.name, elapsed, response.status_code, "http", detail_of(response), size
            )
        for check in spec.nonempty:
            if _empty(json_path(_safe_json(response), check)):
                return response, Sample(
                    spec.name,
                    elapsed,
                    response.status_code,
                    "empty_result",
                    f"nothing at '{check}'",
                    size,
                )
        return response, Sample(spec.name, elapsed, response.status_code, None, None, size)


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


async def _virtual_user(user: VirtualUser, deadline: float) -> None:
    while time.perf_counter() < deadline:
        await user.run_visit(deadline)


async def run_step(
    scenario: Scenario,
    client: httpx.AsyncClient,
    identities: list[dict[str, str]],
    *,
    vus: int,
    duration_s: float,
    max_parallel: int,
    think_scale: float,
    seed: int,
) -> StepResult:
    """Run ``vus`` concurrent users for ``duration_s`` and return what they observed."""
    result = StepResult(vus=vus)
    started = time.perf_counter()
    deadline = started + duration_s
    users = [
        VirtualUser(
            scenario,
            client,
            identities[index % len(identities)],
            random.Random(seed + index),
            max_parallel=max_parallel,
            think_scale=think_scale,
            result=result,
        )
        for index in range(vus)
    ]
    await asyncio.gather(*(_virtual_user(user, deadline) for user in users))
    result.wall_s = time.perf_counter() - started
    return result
