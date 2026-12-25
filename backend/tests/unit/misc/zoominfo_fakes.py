"""Shared setup for ZoomInfo tests: recorded-shape responses and a clean token cache."""

from __future__ import annotations

import httpx
import pytest

from backend.core.connectors.providers.zoominfo.auth import ZoomInfoTokens
from backend.tests.unit.misc.rest_provider_fakes import ProviderRouter, Route, fixture

USERNAME = "api.user@example.com"
PASSWORD_CREDENTIALS = {"username": USERNAME, "password": "correct horse"}


def zi(name):
    return fixture("zoominfo", name)


def install(router: ProviderRouter, monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer every ZoomInfo request, sign-ins included, from the router."""
    router.install(monkeypatch)

    def post(url, **kwargs):
        with httpx.Client() as client:
            return client.post(url, **kwargs)

    monkeypatch.setattr(httpx, "post", post)


def sign_in(name="authenticate"):
    return Route("POST", "/authenticate", body=zi(name))


@pytest.fixture(autouse=True)
def fresh_tokens():
    ZoomInfoTokens._cache.clear()
    yield
    ZoomInfoTokens._cache.clear()
