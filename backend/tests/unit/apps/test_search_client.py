"""Tests for the OpenSearch client helper.

Scope: this covers the client plumbing. These tests verify the disabled
default short-circuits cleanly, the enabled path constructs the
client once (singleton), and ``ping()`` is exception-safe.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import backend.core.clients.search as search_client

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_singleton():
    # Every test starts with a fresh module-level singleton so one
    # test's enabled-path construction can't leak into another
    # test's disabled-path assertion.
    search_client.reset_search_client()
    yield
    search_client.reset_search_client()


def test_disabled_returns_none(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", False)
    assert search_client.get_search_client() is None


def test_disabled_ping_is_false_without_touching_network(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", False)
    # If this reached the network it would raise; we assert it
    # returns False instead, proving the short-circuit.
    assert search_client.ping() is False


def test_enabled_constructs_singleton(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", True)
    monkeypatch.setattr(
        "backend.core.clients.search.settings.opensearch_url",
        "http://os.test:9200",
    )
    fake_instance = MagicMock()
    fake_ctor = MagicMock(return_value=fake_instance)
    with patch("opensearchpy.OpenSearch", fake_ctor):
        first = search_client.get_search_client()
        second = search_client.get_search_client()
    # Same instance returned twice => singleton behavior is intact;
    # constructor called exactly once.
    assert first is fake_instance
    assert second is fake_instance
    assert fake_ctor.call_count == 1


def test_enabled_passes_auth_when_configured(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", True)
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_user", "admin")
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_password", "secret")
    fake_ctor = MagicMock(return_value=MagicMock())
    with patch("opensearchpy.OpenSearch", fake_ctor):
        search_client.get_search_client()
    kwargs = fake_ctor.call_args.kwargs
    assert kwargs["http_auth"] == ("admin", "secret")


def test_enabled_omits_auth_when_blank(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", True)
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_user", "")
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_password", "")
    fake_ctor = MagicMock(return_value=MagicMock())
    with patch("opensearchpy.OpenSearch", fake_ctor):
        search_client.get_search_client()
    assert fake_ctor.call_args.kwargs["http_auth"] is None


def test_ping_returns_true_on_success(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", True)
    fake = MagicMock()
    fake.ping.return_value = True
    with patch("opensearchpy.OpenSearch", return_value=fake):
        assert search_client.ping() is True


def test_ping_returns_false_on_exception(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", True)
    fake = MagicMock()
    fake.ping.side_effect = ConnectionError("nope")
    with patch("opensearchpy.OpenSearch", return_value=fake):
        assert search_client.ping() is False


def test_reset_clears_cached_client(monkeypatch):
    monkeypatch.setattr("backend.core.clients.search.settings.opensearch_enabled", True)
    fake_ctor = MagicMock(return_value=MagicMock())
    with patch("opensearchpy.OpenSearch", fake_ctor):
        search_client.get_search_client()
        search_client.reset_search_client()
        search_client.get_search_client()
    assert fake_ctor.call_count == 2
