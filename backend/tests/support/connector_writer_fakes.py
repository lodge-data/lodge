"""Recorded provider HTTP and stubbed connections for connector writer tests."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import Mock

import httpx
import pytest

from backend.core.connectors.writers import WriteContext
from backend.core.connectors.writers.connection import WriteConnection


@dataclass
class Reply:
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)


class FakeProvider:
    """Answers queued replies per (method, path) and records every request in order."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.routes: dict[tuple[str, str], list[Reply]] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method: str, path: str, *replies: Reply) -> None:
        self.routes.setdefault((method, path), []).extend(replies)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.events.append(f"{request.method} {request.url.path}")
        queue = self.routes.get((request.method, request.url.path))
        if not queue:
            raise AssertionError(f"unexpected request {request.method} {request.url}")
        reply = queue.pop(0)
        return httpx.Response(reply.status, json=reply.body, headers=reply.headers)

    def body(self, index: int) -> Any:
        return json.loads(self.requests[index].content)

    def calls(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path == path]


@pytest.fixture
def write_events() -> list[str]:
    return []


@pytest.fixture
def writer_api(monkeypatch, write_events) -> FakeProvider:
    fake = FakeProvider(write_events)
    real_client = httpx.Client

    def client(**kwargs: Any) -> httpx.Client:
        return real_client(**{**kwargs, "transport": httpx.MockTransport(fake.handler)})

    monkeypatch.setattr("backend.core.connectors.writers.http.httpx.Client", client)
    return fake


@pytest.fixture
def write_context(write_events) -> WriteContext:
    return WriteContext(
        session_factory=Mock(),
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=None,
        actor_id=None,
        background=False,
        before_write=Mock(side_effect=lambda: write_events.append("before_write")),
    )


@dataclass
class StubbedConnection:
    actions: list[str] = field(default_factory=list)
    retired: list[str] = field(default_factory=list)


def stub_connection(
    monkeypatch, module: str, secrets: dict[str, Any], config: dict[str, Any] | None = None
) -> StubbedConnection:
    stub = StubbedConnection()

    def connection(context: WriteContext, connector_type: str, action: str) -> WriteConnection:
        stub.actions.append(action)
        return WriteConnection(config=config or {}, secrets=secrets, account_linked=False)

    monkeypatch.setattr(f"{module}.write_connection", connection)
    monkeypatch.setattr(
        f"{module}.retire_rejected_token", lambda context, token: stub.retired.append(token)
    )
    return stub
