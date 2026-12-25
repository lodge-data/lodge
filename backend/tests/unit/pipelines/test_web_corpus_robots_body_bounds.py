"""robots.txt is read within its size cap, and an oversized one is a robots fetch failure."""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from backend.models.web_corpus import WebCrawlHostPolicy
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.web_corpus.config import CrawlConfig
from backend.modules.web_corpus.robots import ROBOTS_MAX_BYTES, RobotsPolicy, _RobotsState
from backend.modules.web_corpus.url import canonicalize_url
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit


def _corpus() -> Any:
    return SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4(), project_id=uuid.uuid4())


def _robots_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    handler: Any,
    *,
    strict_robots: bool,
) -> tuple[_RobotsState | BaseException, int, WebCrawlHostPolicy]:
    corpus = _corpus()
    policy = WebCrawlHostPolicy(
        tenant_id=corpus.tenant_id,
        corpus_id=corpus.id,
        project_id=corpus.project_id,
        host="example.test",
        min_fetch_interval_seconds=0.0,
    )
    monkeypatch.setattr(RobotsPolicy, "_get_host_policy", lambda self, **_: policy)
    canonical = canonicalize_url("https://example.test/page")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        robots = RobotsPolicy(
            session=MagicMock(),
            storage=LocalFilesystemBackend(tmp_path),
            client=client,
            config=CrawlConfig(strict_robots=strict_robots),
        )
        outcome, peak = traced_peak(
            lambda: robots._robots_state(corpus=corpus, canonical=canonical)
        )
    return outcome, peak, policy


_RULES = b"User-agent: *\nDisallow: /private\n"


def test_a_gzip_bomb_robots_txt_is_obeyed_for_its_first_500_kib(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    outcome, peak, policy = _robots_state(
        monkeypatch,
        tmp_path,
        lambda request: bomb_response(request, asynchronous=False, prefix=_RULES),
        strict_robots=False,
    )

    assert isinstance(outcome, _RobotsState)
    assert outcome.parser is not None
    assert outcome.parser.can_fetch("*", "https://example.test/private") is False
    assert policy.robots_status_code == 200
    assert policy.failure_count == 0
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"


def test_a_gzip_bomb_in_a_robots_redirect_is_never_decoded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return bomb_response(
                request,
                asynchronous=False,
                status_code=302,
                headers={"location": "https://example.test/moved-robots.txt"},
            )
        return httpx.Response(200, content=_RULES)

    outcome, peak, policy = _robots_state(monkeypatch, tmp_path, handler, strict_robots=True)

    assert isinstance(outcome, _RobotsState)
    assert outcome.parser is not None
    assert outcome.parser.can_fetch("*", "https://example.test/private") is False
    assert policy.robots_status_code == 200
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"


def test_a_robots_txt_exactly_at_the_limit_is_parsed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rules = b"User-agent: *\nDisallow: /private\n"
    body = rules + b"#" * (ROBOTS_MAX_BYTES - len(rules))

    outcome, _, policy = _robots_state(
        monkeypatch,
        tmp_path,
        lambda request: httpx.Response(200, content=body),
        strict_robots=True,
    )

    assert isinstance(outcome, _RobotsState)
    assert outcome.parser is not None
    assert outcome.parser.can_fetch("*", "https://example.test/private") is False
    assert policy.robots_status_code == 200
    assert policy.failure_count == 0
