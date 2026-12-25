"""The public match-lists route: its guards run before any work or spend."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import public_list_match as route
from backend.config import settings
from backend.core.clients.fixed_window import WindowCounts
from backend.modules.list_match.run import ListMatchCostCapExceeded, ListMatchInputError

URL = "/api/tools/match-lists"
BODY = {"list_a": [{"name": "Acme"}], "list_b": [{"name": "Acme"}]}
RESULT = {
    "lists": {"a": {"rows": 1, "rows_without_name": 0}, "b": {"rows": 1, "rows_without_name": 0}},
    "pairs_scored": 1,
    "matches": [],
    "non_matches": 0,
    "unmatched": {"a": 1, "b": 1},
    "needs_judgment": {"count": 0, "examples": []},
    "cost": {
        "embedding_model": "m",
        "embedding_tokens": 4,
        "embedding_cost_usd": 0.0,
        "cost_cap_usd": 0.02,
    },
    "elapsed_ms": 1,
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    counted: list[tuple[str, int]] = []

    def fake_count(namespace, identifiers, *, window_seconds):
        counted.append((identifiers[0], window_seconds))
        return WindowCounts(counts=[1], resets_in=60)

    runs: list[route.MatchListsRequest] = []

    def fake_run(payload):
        runs.append(payload)
        return RESULT

    monkeypatch.setattr(route, "count_in_window", fake_count)
    monkeypatch.setattr(route, "_run", fake_run)
    # The address header is believed only behind Lodge's own proxy.
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    app = FastAPI()
    app.include_router(route.router, prefix="/api")
    test_client = TestClient(app)
    test_client.counted = counted  # type: ignore[attr-defined]
    test_client.runs = runs  # type: ignore[attr-defined]
    return test_client


def test_a_run_is_counted_per_address_and_tool_wide_and_never_cached(client) -> None:
    response = client.post(URL, json=BODY, headers={"X-Real-IP": "203.0.113.7"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == RESULT
    assert client.counted == [("ip:203.0.113.7", 600), ("ip:203.0.113.7", 86_400), ("all", 86_400)]
    assert client.runs[0].list_a[0].name == "Acme"


def test_an_oversized_body_is_refused_unread(client) -> None:
    big = json.dumps({"list_a": [{"name": "x" * 1000}] * 5000, "list_b": []})
    response = client.post(URL, content=big, headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert client.runs == [] and client.counted == []


def test_rows_outside_the_schema_are_refused(client) -> None:
    response = client.post(URL, json={"list_a": [{"name": "a", "ssn": "1"}], "list_b": []})
    assert response.status_code == 422
    assert client.runs == []


def test_over_the_limit_is_429_with_retry_after(client, monkeypatch) -> None:
    monkeypatch.setattr(
        route,
        "count_in_window",
        lambda namespace, identifiers, *, window_seconds: WindowCounts(counts=[99], resets_in=120),
    )
    response = client.post(URL, json=BODY)
    assert response.status_code == 429
    assert response.headers["retry-after"] == "120"
    assert client.runs == []


def test_limits_fail_closed_when_redis_is_down(client, monkeypatch) -> None:
    def broken(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(route, "count_in_window", broken)
    response = client.post(URL, json=BODY)
    assert response.status_code == 503
    assert client.runs == []


def test_a_second_concurrent_run_on_one_process_is_turned_away(client) -> None:
    assert route._RUN_SLOT.acquire(blocking=False)
    try:
        response = client.post(URL, json=BODY)
    finally:
        route._RUN_SLOT.release()
    assert response.status_code == 429
    assert client.runs == [] and client.counted == []


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ListMatchInputError("List A has no rows."), 422),
        (ListMatchCostCapExceeded("over the free tool's limit"), 413),
        (RuntimeError("provider exploded"), 503),
    ],
)
def test_run_failures_map_to_plain_statuses_and_free_the_slot(
    client, monkeypatch, error, code
) -> None:
    def failing(payload):
        raise error

    monkeypatch.setattr(route, "_run", failing)
    response = client.post(URL, json=BODY)
    assert response.status_code == code
    assert "provider exploded" not in response.text
    assert route._RUN_SLOT.acquire(blocking=False)
    route._RUN_SLOT.release()


def test_tokens_are_counted_with_the_embedder_tokenizer() -> None:
    assert route._count_tokens(["Acme Widgets, 12 Main Street"]) == 8


def test_more_rows_than_the_limit_are_refused_while_parsing(client) -> None:
    body = json.dumps({"list_a": [{}] * (route.MAX_ROWS + 1), "list_b": [{"name": "a"}]})
    response = client.post(URL, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert client.runs == [] and client.counted == []


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("203.0.113.7", "ip:203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "net:2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "net:2001:db8:1:2::/64"),
        ("::ffff:203.0.113.7", "ip:203.0.113.7"),
        ("unknown", "ip:unknown"),
    ],
)
def test_ipv6_callers_are_limited_per_slash_64(address, key) -> None:
    assert route._limit_key(address) == key


def test_a_failed_run_logs_no_traceback_locals_for_sentry(client, monkeypatch, caplog) -> None:
    def failing(payload):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(route, "_run", failing)
    with caplog.at_level("WARNING", logger=route.__name__):
        response = client.post(
            URL, json={"list_a": [{"name": "Secret Customer"}], "list_b": [{"name": "x"}]}
        )
    assert response.status_code == 503
    records = [record for record in caplog.records if record.name == route.__name__]
    assert records and all(
        record.levelname == "WARNING" and record.exc_info is None for record in records
    )
    assert all("Secret Customer" not in record.getMessage() for record in records)


def test_other_providers_are_capped_on_a_byte_upper_bound() -> None:
    texts = ["Acme Widgets, 12 Main Street", "Café Zürich"]
    assert route._count_tokens_upper_bound(texts) == sum(len(text.encode()) for text in texts)
    assert route._count_tokens_upper_bound(texts) >= route._count_tokens(texts)


class _Price:
    input_price_per_1m = 0.02


def _stub_run_dependencies(monkeypatch, *, preferred):
    from contextlib import contextmanager

    from backend.core.llm.config import EmbeddingConfig

    active = EmbeddingConfig(
        api_key="k",
        base_url=None,
        model="gemini-embedding-001",
        dimensions=3072,
        provider="google_ai_studio",
    )
    calls: dict = {}

    @contextmanager
    def fake_session():
        yield object()

    def fake_active(session):
        calls["spend_gate"] = True
        return active

    def fake_named(session, model_ref):
        calls["named"] = model_ref
        return preferred

    def fake_run(list_a, list_b, **kwargs):
        calls.update(kwargs)
        return RESULT

    monkeypatch.setattr(route, "get_session", fake_session)
    monkeypatch.setattr(route, "get_active_embedder", fake_active)
    monkeypatch.setattr(route, "embedder_for_model", fake_named)
    monkeypatch.setattr(route, "find_by_provider_and_id", lambda s, p, m: _Price())
    monkeypatch.setattr(route, "build_active_embedder", lambda config, **_: config)
    monkeypatch.setattr(route, "run_list_match", fake_run)
    return calls


def test_the_run_prefers_openai_and_still_passes_the_spend_gate(monkeypatch) -> None:
    from backend.core.llm.config import EmbeddingConfig

    openai = EmbeddingConfig(
        api_key="k",
        base_url=None,
        model="text-embedding-3-small",
        dimensions=1536,
        provider="openai",
    )
    calls = _stub_run_dependencies(monkeypatch, preferred=openai)
    route._run(route.MatchListsRequest.model_validate(BODY))
    assert calls["spend_gate"] is True
    assert calls["named"] == route.PREFERRED_EMBEDDING_MODEL
    assert calls["embed_texts"] is openai
    assert calls["tokens_exact"] is True
    assert calls["count_tokens"] is route._count_tokens


def test_the_run_falls_back_to_the_active_embedder_on_an_upper_bound(monkeypatch) -> None:
    calls = _stub_run_dependencies(monkeypatch, preferred=None)
    route._run(route.MatchListsRequest.model_validate(BODY))
    assert calls["embed_texts"].provider == "google_ai_studio"
    assert calls["tokens_exact"] is False
    assert calls["count_tokens"] is route._count_tokens_upper_bound
