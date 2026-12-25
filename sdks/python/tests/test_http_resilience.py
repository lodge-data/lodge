"""ETag revalidation and Retry-After handling in the hand-written client."""

from __future__ import annotations

import httpx
import pytest
from lodge_sdk import ApiError, LodgeClient
from lodge_sdk import client as client_module
from lodge_sdk.http_resilience import RetryPolicy
from lodge_sdk.operations import OperationRequestError


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", slept.append)
    return slept


def test_a_repeated_read_revalidates_and_reuses_the_body() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("if-none-match"))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, headers={"ETag": '"v1"'})
        return httpx.Response(200, json={"items": [1]}, headers={"ETag": '"v1"'})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        assert c.request("GET", "/api/x", params={"a": 1}) == {"items": [1]}
        assert c.request("GET", "/api/x", params={"a": 1}) == {"items": [1]}
        assert c.request("GET", "/api/x", params={"a": 2}) == {"items": [1]}
    assert seen == [None, '"v1"', None]


def test_revalidation_can_be_turned_off() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("if-none-match"))
        return httpx.Response(200, json={}, headers={"ETag": '"v1"'})

    with LodgeClient(
        base_url="https://lodge.test",
        transport=httpx.MockTransport(handler),
        etag_cache_size=0,
    ) as c:
        c.request("GET", "/api/x")
        c.request("GET", "/api/x")
    assert seen == [None, None]


def test_a_refusal_with_retry_after_is_retried_with_bounded_jitter(_no_sleep) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(429, json={"detail": "busy"}, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"ok": True})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        assert c.request("POST", "/api/x", json_body={"a": 1}) == {"ok": True}
    assert calls == 3
    assert len(_no_sleep) == 2 and all(1 <= delay <= 1.5 for delay in _no_sleep)


def test_retries_stop_at_the_policy_limit(_no_sleep) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "busy"}, headers={"Retry-After": "30"})

    with LodgeClient(
        base_url="https://lodge.test",
        transport=httpx.MockTransport(handler),
        retry=RetryPolicy(max_retries=2, max_delay_seconds=5),
    ) as c:
        with pytest.raises(ApiError) as raised:
            c.request("GET", "/api/x")
    assert raised.value.status == 503
    assert _no_sleep == [5, 5]


def test_a_refusal_without_retry_after_is_not_retried(_no_sleep) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, json={"detail": {"code": "allowance_exhausted"}})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ApiError):
            c.request("GET", "/api/x")
    assert calls == 1 and _no_sleep == []


_BUSY = {"detail": "busy"}
_RUN_ID = "00000000-0000-4000-8000-000000000203"
_TYPE_ID = "00000000-0000-4000-8000-000000000202"
_ENTITY = "00000000-0000-4000-8000-000000000201"
_PROJECT = "00000000-0000-4000-8000-000000000200"


def test_a_post_write_is_not_repeated_after_a_503_without_an_idempotency_key(_no_sleep) -> None:
    """A 503 can arrive after the write committed, so only the caller may retry it."""

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json=_BUSY, headers={"Retry-After": "1"})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ApiError) as raised:
            c.request("POST", "/api/x", json_body={"a": 1})
    assert raised.value.status == 503
    assert calls == 1 and _no_sleep == []


def test_a_deduplicated_post_write_is_retried_after_a_503_and_carries_its_key(_no_sleep) -> None:
    keys: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key"))
        if len(keys) == 1:
            return httpx.Response(503, json=_BUSY, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"ok": True})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        sent = {"headers": {"Idempotency-Key": "k-1"}, "deduplicated": True}
        assert c.request("POST", "/api/x", json_body={"a": 1}, **sent) == {"ok": True}
    assert keys == ["k-1", "k-1"]


def test_a_key_header_alone_does_not_make_a_write_retryable(_no_sleep) -> None:
    """Only routes that deduplicate by the key make its retry safe; the caller says so."""

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json=_BUSY, headers={"Retry-After": "1"})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ApiError):
            c.request("POST", "/api/x", json_body={}, headers={"Idempotency-Key": "k-1"})
    assert calls == 1


def test_a_post_that_only_reads_is_still_retried_after_a_503(_no_sleep) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json=_BUSY, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"items": []})

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        assert c.request("POST", "/api/x", json_body={}, read=True) == {"items": []}
    assert calls == 2


def test_the_default_timeout_outlasts_the_gateways_60_seconds() -> None:
    with LodgeClient(base_url="https://lodge.test") as c:
        assert c._http.timeout.read == 65.0


def _operation_handler(seen: list[str], keys: list[str | None], status: str):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.path.endswith("/operation-types"):
            return httpx.Response(
                200, json=[{"id": _TYPE_ID, "name": "dispatch", "status": "active"}]
            )
        keys.append(request.headers.get("idempotency-key"))
        if len(keys) == 1:
            return httpx.Response(503, json=_BUSY, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"id": _RUN_ID, "status": status})

    return handler


def test_a_keyed_apply_is_retried_and_an_approved_replay_is_not_executed_again(
    _no_sleep,
) -> None:
    seen: list[str] = []
    keys: list[str | None] = []
    transport = httpx.MockTransport(_operation_handler(seen, keys, "approved"))

    with LodgeClient(base_url="https://lodge.test", transport=transport) as c:
        run = c.operations(_PROJECT).apply_operation(
            "dispatch", target_entity_id=_ENTITY, idempotency_key="dispatch-1"
        )

    assert run["status"] == "approved"
    assert keys == ["dispatch-1", "dispatch-1"]
    assert not any(call.endswith("/execute") for call in seen)


def test_an_unkeyed_apply_is_not_repeated_after_a_503(_no_sleep) -> None:
    seen: list[str] = []
    keys: list[str | None] = []
    transport = httpx.MockTransport(_operation_handler(seen, keys, "succeeded"))

    with LodgeClient(base_url="https://lodge.test", transport=transport) as c:
        with pytest.raises(ApiError):
            c.operations(_PROJECT).apply_operation("dispatch", target_entity_id=_ENTITY)
    assert keys == [None]


@pytest.mark.parametrize("key", ["", "has space", "x" * 201, "café"])
def test_an_invalid_idempotency_key_is_refused_before_any_request(key: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    with LodgeClient(base_url="https://lodge.test", transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(OperationRequestError):
            c.operations(_PROJECT).apply_operation(
                "dispatch", target_entity_id=_ENTITY, idempotency_key=key
            )
