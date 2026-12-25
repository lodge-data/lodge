"""Parse and validate a load-test scenario file.

A scenario is data: the requests an app really makes, how they chain, and how
often each user journey happens. Nothing in this module knows any app, route
or customer; every name and body comes from the scenario file.
"""

from __future__ import annotations

import itertools
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_WHOLE = re.compile(r"^\$\{([A-Za-z_][\w.]*)\}$")
_INLINE = re.compile(r"\$\{([A-Za-z_][\w.]*)\}")


class ScenarioError(ValueError):
    """The scenario file is malformed or names something it does not define."""


@dataclass(frozen=True)
class Pager:
    """Repeat one request to walk a paged result.

    ``offset`` pagers add ``step`` to a query parameter each page. ``cursor``
    pagers copy a value from the response into the next request body.
    """

    kind: str
    max_pages: int
    offset_query: str | None = None
    step: int = 0
    more_paths: tuple[str, ...] = ()
    cursor_response_paths: tuple[str, ...] = ()
    cursor_request_path: str | None = None


@dataclass(frozen=True)
class RequestSpec:
    name: str
    method: str
    path: str
    query: dict[str, Any]
    json: Any
    headers: dict[str, str]
    expect: tuple[int, ...]
    nonempty: tuple[str, ...]
    extract: dict[str, str]
    pager: Pager | None
    foreach: dict[str, Any]


@dataclass(frozen=True)
class Step:
    """One sequential request, or a group issued concurrently."""

    parallel: bool
    requests: tuple[RequestSpec, ...]


@dataclass(frozen=True)
class Flow:
    name: str
    bind: dict[str, str]
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class SessionItem:
    """Either one named flow, or a weighted random choice repeated a random number of times."""

    flow: str | None
    choose: tuple[tuple[str, float], ...]
    times: tuple[int, int]


@dataclass(frozen=True)
class Auth:
    mode: str
    token_env: str | None = None
    login_path: str | None = None
    email_env: str | None = None
    password_env: str | None = None


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    variables: dict[str, Any]
    auth: Auth
    flows: dict[str, Flow]
    session: tuple[SessionItem, ...]
    think_ms: tuple[int, int]
    headers: dict[str, str] = field(default_factory=dict)
    seed: dict[str, Any] = field(default_factory=dict)


def load_scenario(path: Path, environ: dict[str, str] | None = None) -> Scenario:
    environ = dict(os.environ) if environ is None else environ
    try:
        raw = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise ScenarioError(f"{path}: not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ScenarioError(f"{path}: top level must be a mapping")
    variables = _variables(raw.get("vars") or {}, environ)
    flows = {name: _flow(name, body) for name, body in (raw.get("flows") or {}).items()}
    if not flows:
        raise ScenarioError("scenario defines no flows")
    session = tuple(_session_item(item) for item in raw.get("session") or [])
    if not session:
        raise ScenarioError("scenario defines no session")
    scenario = Scenario(
        name=_required(raw, "name"),
        description=str(raw.get("description", "")),
        variables=variables,
        auth=_auth(raw.get("auth") or {}),
        flows=flows,
        session=session,
        think_ms=_pair(raw.get("think_ms", [0, 0]), "think_ms"),
        headers={str(k): str(v) for k, v in (raw.get("headers") or {}).items()},
        seed=raw.get("seed") or {},
    )
    _check_references(scenario)
    return scenario


def _required(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise ScenarioError(f"'{key}' is required and must be a non-empty string")
    return value


def _pair(value: Any, label: str) -> tuple[int, int]:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(isinstance(v, int) and v >= 0 for v in value)
        or value[0] > value[1]
    ):
        raise ScenarioError(f"'{label}' must be [min, max] non-negative integers, min <= max")
    return value[0], value[1]


def _variables(raw: dict[str, Any], environ: dict[str, str]) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for name, spec in raw.items():
        if isinstance(spec, dict) and "env" in spec:
            value = environ.get(spec["env"], spec.get("default"))
            if value is None:
                raise ScenarioError(f"variable '{name}' needs environment variable {spec['env']}")
            resolved[name] = value
        elif isinstance(spec, dict) and "range" in spec:
            start, stop = spec["range"]
            resolved[name] = [str(v) for v in range(int(start), int(stop))]
        elif isinstance(spec, dict) and "concat" in spec:
            parts = [resolved.get(part) for part in spec["concat"]]
            if not all(isinstance(part, list) for part in parts):
                raise ScenarioError(f"variable '{name}': concat needs earlier list variables")
            resolved[name] = [item for part in parts for item in part]
        else:
            resolved[name] = spec
    return resolved


def _auth(raw: dict[str, Any]) -> Auth:
    mode = raw.get("mode", "none")
    if mode == "none":
        return Auth(mode="none")
    if mode == "bearer":
        return Auth(mode="bearer", token_env=_required(raw, "token_env"))
    if mode == "login":
        return Auth(
            mode="login",
            login_path=_required(raw, "login_path"),
            email_env=_required(raw, "email_env"),
            password_env=_required(raw, "password_env"),
        )
    if mode == "auto":
        return Auth(
            mode="auto",
            token_env=_required(raw, "token_env"),
            login_path=_required(raw, "login_path"),
            email_env=_required(raw, "email_env"),
            password_env=_required(raw, "password_env"),
        )
    raise ScenarioError(f"auth.mode must be none, bearer, login or auto, got {mode!r}")


def _pager(raw: dict[str, Any] | None) -> Pager | None:
    if raw is None:
        return None
    kind = raw.get("kind")
    max_pages = int(raw.get("max_pages", 1))
    if max_pages < 1:
        raise ScenarioError("pager.max_pages must be at least 1")
    more = tuple(raw.get("more", []))
    if kind == "offset":
        return Pager(
            kind="offset",
            max_pages=max_pages,
            offset_query=_required(raw, "offset_query"),
            step=int(raw["step"]),
            more_paths=more,
        )
    if kind == "cursor":
        return Pager(
            kind="cursor",
            max_pages=max_pages,
            more_paths=more,
            cursor_response_paths=tuple(raw["cursor_response"]),
            cursor_request_path=_required(raw, "cursor_request"),
        )
    raise ScenarioError(f"pager.kind must be offset or cursor, got {kind!r}")


def _request(raw: dict[str, Any]) -> RequestSpec:
    method = str(raw.get("method", "GET")).upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        raise ScenarioError(f"unsupported method {method}")
    expect = raw.get("expect", [200])
    return RequestSpec(
        name=_required(raw, "name"),
        method=method,
        path=_required(raw, "path"),
        query=raw.get("query") or {},
        json=raw.get("json"),
        headers={str(k): str(v) for k, v in (raw.get("headers") or {}).items()},
        expect=tuple(int(code) for code in expect),
        nonempty=tuple(raw.get("nonempty") or ()),
        extract=dict(raw.get("extract") or {}),
        pager=_pager(raw.get("pager")),
        foreach=dict(raw.get("foreach") or {}),
    )


def _flow(name: str, raw: dict[str, Any]) -> Flow:
    steps: list[Step] = []
    for item in raw.get("steps") or []:
        if "parallel" in item:
            steps.append(Step(True, tuple(_request(r) for r in item["parallel"])))
        elif "request" in item:
            steps.append(Step(False, (_request(item["request"]),)))
        else:
            raise ScenarioError(f"flow {name}: a step needs 'request' or 'parallel'")
    if not steps:
        raise ScenarioError(f"flow {name} has no steps")
    bind: dict[str, str] = {}
    for variable, spec in (raw.get("bind") or {}).items():
        if not isinstance(spec, dict) or "choice" not in spec:
            raise ScenarioError(f"flow {name}: bind '{variable}' must be {{choice: <list var>}}")
        bind[variable] = str(spec["choice"])
    return Flow(name=name, bind=bind, steps=tuple(steps))


def _session_item(raw: dict[str, Any]) -> SessionItem:
    times = _pair(raw.get("times", [1, 1]), "times")
    if "flow" in raw:
        return SessionItem(flow=str(raw["flow"]), choose=(), times=times)
    options = raw.get("choose")
    if not options:
        raise ScenarioError("a session item needs 'flow' or 'choose'")
    return SessionItem(
        flow=None,
        choose=tuple((str(o["flow"]), float(o.get("weight", 1))) for o in options),
        times=times,
    )


def _check_references(scenario: Scenario) -> None:
    for item in scenario.session:
        for name in [item.flow] if item.flow else [flow for flow, _ in item.choose]:
            if name not in scenario.flows:
                raise ScenarioError(f"session names unknown flow '{name}'")
    for flow in scenario.flows.values():
        for variable, source in flow.bind.items():
            if not isinstance(scenario.variables.get(source), list):
                raise ScenarioError(
                    f"flow {flow.name}: bind '{variable}' needs list variable '{source}'"
                )


def lookup(context: dict[str, Any], dotted: str) -> Any:
    """Resolve ``a.b.0.c`` through nested dicts and lists."""
    current: Any = context
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise ScenarioError(f"'{dotted}' is not defined (stopped at '{part}')")
    return current


def render(value: Any, context: dict[str, Any]) -> Any:
    """Substitute ``${name}`` references. A value that is only a reference keeps its type."""
    if isinstance(value, str):
        whole = _WHOLE.match(value)
        if whole:
            return lookup(context, whole.group(1))
        return _INLINE.sub(lambda m: str(lookup(context, m.group(1))), value)
    if isinstance(value, list):
        return [render(item, context) for item in value]
    if isinstance(value, dict):
        return {key: render(item, context) for key, item in value.items()}
    return value


def expand(spec: RequestSpec, context: dict[str, Any]) -> list[dict[str, Any]]:
    """The contexts a request runs under: one per combination of its ``foreach`` lists."""
    if not spec.foreach:
        return [context]
    names = list(spec.foreach)
    lists = []
    for name in names:
        values = render(spec.foreach[name], context)
        if not isinstance(values, list) or not values:
            raise ScenarioError(f"foreach '{name}' must resolve to a non-empty list")
        lists.append(values)
    return [{**context, **dict(zip(names, combo))} for combo in itertools.product(*lists)]


def json_path(document: Any, dotted: str) -> Any:
    """Return the value at a dotted path in a response, or None when absent."""
    current = document
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current
