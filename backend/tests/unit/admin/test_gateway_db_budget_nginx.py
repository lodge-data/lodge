"""The API's request database budget follows each nginx location's deadline."""

from __future__ import annotations

import pickle
import re
import time
from pathlib import Path

import pytest

from backend.core.db import statement_budget as budget_module
from backend.core.db.statement_budget import request_db_scope, statement_budget
from backend.core.middleware.gateway_db_budget import (
    GATEWAY_MARGIN_SECONDS,
    gateway_db_budget_seconds,
    gateway_timeout_seconds,
)

pytestmark = pytest.mark.unit

NGINX = Path(__file__).resolve().parents[4] / "nginx"
#: Read timeouts at least this long only bound the silence of a stream.
_STREAMING_SECONDS = 3600
#: nginx's own default when a location sets none.
_NGINX_DEFAULT_READ_TIMEOUT = 60.0

# One request path each nginx location that proxies to the API would serve.
# A new /api/ location fails the test below until it is listed here, and so
# until the middleware's table is checked against it.
SAMPLE_PATHS = {
    "^~ /api/research/stream": "/api/research/stream/abc/attach",
    "~ ^/api/(embeds|share-links|objects|media)/": "/api/media/abc",
    "^~ /api/public-apps/": "/api/public-apps/abc/entities",
    "/api/": "/api/ontology/entities/page",
    "~ ^/api/projects/[^/]+/files/upload/sessions/[^/]+/chunks/[0-9]+$": (
        "/api/projects/p/files/upload/sessions/s/chunks/3"
    ),
    "~ ^/api/projects/[^/]+/files/upload/sessions/[^/]+/complete$": (
        "/api/projects/p/files/upload/sessions/s/complete"
    ),
    "~ ^/api/model-deployments/[^/]+/infer$": "/api/model-deployments/d/infer",
    "~ ^/api/(docs(/oauth2-redirect)?|redoc)$": "/api/docs",
    "^~ /api/internal/realtime/": "/api/internal/realtime/authorize",
    "^~ /.well-known/oauth-": "/.well-known/oauth-authorization-server",
    r"~ ^/\.well-known/(mcp-registry-auth|openai-apps-challenge|glama\.json)$": (
        "/.well-known/glama.json"
    ),
    "= /health": "/health",
    "^~ /healthz/": "/healthz/ready",
    "/ws/": "/ws/stream",
}


def _api_locations() -> dict[str, float]:
    """Each API-proxying location's pattern and read timeout in seconds."""

    found: dict[str, float] = {}
    for conf in ("nginx.conf", "app-server.conf", "file-uploads.conf", "model-inference.conf"):
        text = (NGINX / conf).read_text()
        for match in re.finditer(r"^\s*location\s+([^{]+?)\s*\{", text, re.M):
            depth, end = 1, match.end()
            while depth:
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                end += 1
            body = text[match.end() : end]
            if "proxy_pass http://lodge_api;" not in body:
                continue
            timeout = re.search(r"proxy_read_timeout\s+(\d+)s;", body)
            found[match.group(1)] = (
                float(timeout.group(1)) if timeout else _NGINX_DEFAULT_READ_TIMEOUT
            )
    return found


def test_every_api_location_has_a_sample_path() -> None:
    assert set(_api_locations()) == set(SAMPLE_PATHS)


@pytest.mark.parametrize("location", sorted(SAMPLE_PATHS))
def test_budget_matches_the_location_read_timeout(location: str) -> None:
    nginx_timeout = _api_locations()[location]
    path = SAMPLE_PATHS[location]
    if nginx_timeout >= _STREAMING_SECONDS:
        assert gateway_timeout_seconds(path) is None
        assert gateway_db_budget_seconds(path) is None
    else:
        assert gateway_timeout_seconds(path) == nginx_timeout
        assert gateway_db_budget_seconds(path) == nginx_timeout - GATEWAY_MARGIN_SECONDS


@pytest.mark.parametrize("path", ["/", "/assets/app.js", "/a/some-app", "/share/x", "/embed/x"])
def test_paths_nginx_does_not_proxy_to_the_api_are_not_bounded(path: str) -> None:
    assert gateway_db_budget_seconds(path) is None


def test_the_default_budget_is_just_under_the_gateway() -> None:
    assert gateway_db_budget_seconds("/api/anything") == 55.0


def test_a_request_scope_bounds_statements_and_lifts_its_total_on_response_start() -> None:
    with request_db_scope(statement_ms=50_000, total_seconds=0.05) as scope:
        assert budget_module._allowed_ms(None, scope) <= 50
        time.sleep(0.06)
        with pytest.raises(budget_module.StatementBudgetExceeded):
            budget_module._allowed_ms(None, scope)
        scope.response_started()
        assert budget_module._allowed_ms(None, scope) == 50_000
        assert budget_module.remaining_budget_seconds() is None


def test_an_inner_budget_only_tightens_the_request_scope() -> None:
    with request_db_scope(statement_ms=55_000, total_seconds=55):
        with statement_budget(statement_ms=15_000, total_seconds=30):
            allowed = budget_module._allowed_ms(
                budget_module._current.get(), budget_module._live_request()
            )
            assert allowed == 15_000
        with statement_budget(statement_ms=900_000, total_seconds=900):
            allowed = budget_module._allowed_ms(
                budget_module._current.get(), budget_module._live_request()
            )
            assert 54_000 < allowed <= 55_000


def test_a_cancelled_request_refuses_its_next_statement() -> None:
    with request_db_scope(statement_ms=55_000, total_seconds=55) as scope:
        assert scope.cancel() == 0
        with pytest.raises(budget_module.StatementBudgetExceeded):
            budget_module._allowed_ms(None, budget_module._live_request())


def test_a_released_scope_bounds_and_cancels_nothing() -> None:
    with request_db_scope(statement_ms=1_000, total_seconds=1) as scope:
        scope.release()
        assert scope.cancel() == 0
        assert not scope.cancelled
        assert budget_module._live_request() is None
        assert budget_module.capture_statement_budget() is None
    assert budget_module._request.get() is None


def test_capture_folds_the_request_scope_into_a_picklable_budget() -> None:
    with request_db_scope(statement_ms=55_000, total_seconds=55):
        with statement_budget(statement_ms=15_000, total_seconds=30, idle_transaction_ms=5_000):
            captured = budget_module.capture_statement_budget()
    assert captured is not None
    restored = pickle.loads(pickle.dumps(captured))
    assert restored.statement_ms == 15_000
    assert restored.idle_transaction_ms == 5_000
    assert restored.deadline - time.monotonic() <= 30


def test_capture_after_response_start_keeps_the_statement_bound_only() -> None:
    with request_db_scope(statement_ms=55_000, total_seconds=55) as scope:
        scope.response_started()
        captured = budget_module.capture_statement_budget()
        assert captured is not None
        with budget_module.restored_statement_budget(captured):
            assert budget_module._allowed_ms(budget_module._current.get(), None) == 55_000
