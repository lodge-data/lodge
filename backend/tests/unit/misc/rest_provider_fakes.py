"""An httpx transport that answers provider requests from fixture files, in order."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "connectors"


def fixture(provider: str, name: str) -> Any:
    return json.loads((FIXTURES / provider / f"{name}.json").read_text())


@dataclass
class Route:
    method: str
    path: str
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    when: Callable[[httpx.Request], bool] = lambda _request: True


class ProviderRouter:
    """Each request consumes the first unused matching route; unmatched requests fail."""

    def __init__(self, routes: list[Route]) -> None:
        self.routes = list(routes)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for index, route in enumerate(self.routes):
            if (
                route.method == request.method
                and route.path == request.url.path
                and route.when(request)
            ):
                self.routes.pop(index)
                if route.body is None:
                    return httpx.Response(route.status, headers=route.headers)
                return httpx.Response(route.status, json=route.body, headers=route.headers)
        raise AssertionError(f"Unexpected request {request.method} {request.url}")

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        original = httpx.Client
        transport = httpx.MockTransport(self)
        monkeypatch.setattr(
            "backend.core.connectors.providers.rest_api.httpx.Client",
            lambda **kwargs: original(transport=transport, **kwargs),
        )

    def sent(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path == path]


def body(request: httpx.Request) -> Any:
    return json.loads(request.content)


def param(name: str, value: str) -> Callable[[httpx.Request], bool]:
    return lambda request: request.url.params.get(name) == value


def no_param(name: str) -> Callable[[httpx.Request], bool]:
    return lambda request: name not in request.url.params
