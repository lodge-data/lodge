"""Outbound delivery posters never decode a hostile receiver's whole body.

Webhook, alert, and audit test deliveries post to URLs a tenant chose. The
receiver's status line decides the outcome; its body is at most an error
message. A gzip bomb answer must not decode past a small cap, and the status
code must survive so retry classification stays right.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
import respx

from backend.enterprise.api import admin_audit_destinations as destinations
from backend.modules.alerting.http_poster import HttpxPoster as AlertPoster
from backend.modules.webhooks.dispatcher_types import (
    WEBHOOK_ERROR_BODY_MAX_BYTES,
)
from backend.modules.webhooks.dispatcher_types import (
    HttpxPoster as WebhookPoster,
)
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_URL = "https://receiver.example/hook"


def _serve_bomb(router: respx.MockRouter, *, status_code: int) -> None:
    router.post(_URL).mock(
        side_effect=lambda request: bomb_response(
            request, asynchronous=False, status_code=status_code
        )
    )


def _post_webhook():
    return WebhookPoster().post(_URL, raw_body=b"{}", json_body={}, headers={}, timeout_seconds=5.0)


def test_webhook_error_body_bomb_keeps_status_and_stays_bounded(
    mock_httpx: respx.MockRouter,
) -> None:
    _serve_bomb(mock_httpx, status_code=500)

    outcome, peak = traced_peak(_post_webhook)

    assert peak < PEAK_BUDGET_BYTES, peak
    assert outcome.status_code == 500
    assert outcome.error == (
        f"the receiver's error body is larger than {WEBHOOK_ERROR_BODY_MAX_BYTES} bytes"
    )


def test_webhook_success_body_bomb_is_never_decoded(mock_httpx: respx.MockRouter) -> None:
    _serve_bomb(mock_httpx, status_code=200)

    outcome, peak = traced_peak(_post_webhook)

    assert peak < PEAK_BUDGET_BYTES, peak
    assert outcome.status_code == 200
    assert outcome.error is None


def test_webhook_small_error_body_is_kept_whole(mock_httpx: respx.MockRouter) -> None:
    mock_httpx.post(_URL).mock(return_value=httpx.Response(422, text="bad payload shape"))

    outcome = _post_webhook()

    assert outcome.status_code == 422
    assert outcome.error == "bad payload shape"


def test_alert_poster_body_bomb_is_never_decoded(mock_httpx: respx.MockRouter) -> None:
    _serve_bomb(mock_httpx, status_code=200)

    outcome, peak = traced_peak(
        lambda: AlertPoster().post(_URL, json_body={}, headers={}, timeout=5.0)
    )

    assert peak < PEAK_BUDGET_BYTES, peak
    assert outcome == (200, None)


def _audit_destination() -> SimpleNamespace:
    return SimpleNamespace(
        kind="generic",
        url=_URL,
        hmac_secret="test-hmac-secret",
        auth_header_name=None,
        auth_header_value=None,
    )


@contextmanager
def _no_session():
    yield None


def _send_audit_test(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(destinations, "get_session", _no_session)
    monkeypatch.setattr(
        destinations,
        "_get_destination_for_admin",
        lambda _session, _admin, _destination_id: _audit_destination(),
    )
    return destinations.test_destination(uuid.uuid4(), admin=SimpleNamespace())


def test_audit_test_delivery_error_body_bomb_keeps_status_and_stays_bounded(
    mock_httpx: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve_bomb(mock_httpx, status_code=502)

    outcome, peak = traced_peak(lambda: _send_audit_test(monkeypatch))

    assert peak < PEAK_BUDGET_BYTES, peak
    assert outcome.ok is False
    assert outcome.http_status == 502
    assert outcome.error == (
        f"the destination's error body is larger than "
        f"{destinations.TEST_DELIVERY_ERROR_BODY_MAX_BYTES} bytes"
    )


def test_audit_test_delivery_small_error_body_is_reported(
    mock_httpx: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_httpx.post(_URL).mock(return_value=httpx.Response(401, text="bad token"))

    outcome = _send_audit_test(monkeypatch)

    assert outcome.http_status == 401
    assert outcome.error == "bad token"
