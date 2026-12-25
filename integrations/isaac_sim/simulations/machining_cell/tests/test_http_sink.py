"""The HTTP publisher honors the intake's batch limits, retry signals and credential rules."""

from __future__ import annotations

import json

import pytest

from cellsim import HttpSink, Message
from cellsim.http_sink import IntakeError, ingest_url


class FakeIntake:
    def __init__(self, answers=None):
        self.requests: list[tuple[str, bytes, dict[str, str]]] = []
        self.answers = list(answers or [])

    def __call__(self, url, body, headers):
        self.requests.append((url, body, headers))
        if self.answers:
            return self.answers.pop(0)
        return 200, {}, b'{"results": []}'


def message(n: int, pad: int = 0) -> Message:
    payload = {"timestamp": n, "metrics": [], "pad": "x" * pad}
    return Message(f"spBv1.0/g/DDATA/n/D{n}", payload, 0.0)


def sink(intake, **kwargs):
    kwargs.setdefault("sleep", lambda s: None)
    return HttpSink("https://lodge.example/", "mti_secret", transport=intake, **kwargs)


def test_posts_ndjson_with_the_bearer_token_to_the_ingest_endpoint():
    intake = FakeIntake()
    s = sink(intake)
    s(message(1))
    s.close()
    url, body, headers = intake.requests[0]
    assert url == "https://lodge.example/api/machine-intake/ingest"
    assert headers["Authorization"] == "Bearer mti_secret"
    assert headers["Content-Type"] == "application/x-ndjson"
    assert json.loads(body) == {"topic": "spBv1.0/g/DDATA/n/D1", "payload": message(1).payload}


def test_a_request_never_carries_more_than_1000_lines():
    intake = FakeIntake()
    s = sink(intake, flush_interval_s=1e9)
    for n in range(2500):
        s(message(n))
    s.close()
    counts = [len(body.splitlines()) for _, body, _ in intake.requests]
    assert counts == [1000, 1000, 500]


def test_a_request_never_exceeds_four_mebibytes():
    intake = FakeIntake()
    s = sink(intake, flush_interval_s=1e9)
    for n in range(30):
        s(message(n, pad=300_000))
    s.close()
    assert len(intake.requests) > 1
    assert all(len(body) <= 4 * 1024 * 1024 for _, body, _ in intake.requests)
    assert sum(len(body.splitlines()) for _, body, _ in intake.requests) == 30


def test_a_message_too_large_for_any_request_is_refused_not_dropped():
    s = sink(FakeIntake())
    with pytest.raises(IntakeError):
        s(message(1, pad=5 * 1024 * 1024))


def test_429_waits_for_retry_after_then_resends_the_same_batch():
    intake = FakeIntake([(429, {"Retry-After": "7"}, b"{}"), (200, {}, b'{"results": []}')])
    waits: list[float] = []
    s = sink(intake, sleep=waits.append)
    s(message(1))
    s.close()
    assert waits == [7.0]
    assert len(intake.requests) == 2
    assert intake.requests[0][1] == intake.requests[1][1]
    assert s.stats.throttled == 1


def test_a_batch_that_stays_throttled_fails_loudly():
    intake = FakeIntake([(429, {"retry-after": "1"}, b"{}")] * 20)
    s = sink(intake)
    s(message(1))
    with pytest.raises(IntakeError):
        s.close()


def test_auth_failure_is_not_retried():
    intake = FakeIntake([(401, {}, b'{"detail": "bad token"}')])
    s = sink(intake)
    s(message(1))
    with pytest.raises(IntakeError, match="401"):
        s.close()
    assert len(intake.requests) == 1


def test_rejections_are_counted_by_code():
    receipt = {
        "results": [
            {"index": 0, "status": "accepted"},
            {"index": 1, "status": "rejected", "code": "group_not_allowed"},
        ]
    }
    s = sink(FakeIntake([(200, {}, json.dumps(receipt).encode())]))
    s(message(1))
    s(message(2))
    s.flush()
    assert s.stats.outcomes == {"accepted": 1, "rejected": 1}
    assert s.stats.rejections == {"group_not_allowed": 1}


def test_only_mti_tokens_and_safe_urls_are_accepted():
    with pytest.raises(ValueError):
        HttpSink("https://lodge.example", "not-a-token")
    with pytest.raises(ValueError):
        ingest_url("http://lodge.example")
    with pytest.raises(ValueError):
        ingest_url("ftp://lodge.example")
    assert ingest_url("http://localhost:8000") == "http://localhost:8000/api/machine-intake/ingest"
