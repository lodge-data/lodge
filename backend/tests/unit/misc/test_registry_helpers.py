"""Unit tests for the registry value-sanitization helpers.

These clamp values from public catalog JSON before they hit the DB, so
malformed upstream entries can't poison a row. Part of a security
review's "LOW severity" cleanup.
"""

from __future__ import annotations

import math
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

import backend.core.llm.registry as registry_mod
from backend.core.llm.registry import (
    _safe_context,
    _safe_float,
    kick_initial_refresh_background,
    needs_initial_refresh,
)

pytestmark = pytest.mark.unit


class TestSafeFloat:
    def test_valid_float(self):
        assert _safe_float(0.00001) == 0.00001

    def test_valid_int(self):
        assert _safe_float(3) == 3.0

    def test_valid_string_number(self):
        assert _safe_float("2.5") == 2.5

    def test_none_returns_none(self):
        assert _safe_float(None) is None

    def test_nan_rejected(self):
        assert _safe_float(float("nan")) is None

    def test_positive_infinity_rejected(self):
        assert _safe_float(float("inf")) is None

    def test_negative_infinity_rejected(self):
        assert _safe_float(float("-inf")) is None

    def test_negative_number_rejected(self):
        # Prices are never negative.
        assert _safe_float(-0.01) is None

    def test_garbage_string_returns_none(self):
        assert _safe_float("not a number") is None

    def test_zero_is_valid(self):
        # Free models exist. 0 is not the same as missing.
        assert _safe_float(0) == 0.0


class TestSafeContext:
    def test_valid_int(self):
        assert _safe_context(128000) == 128000

    def test_valid_string(self):
        assert _safe_context("128000") == 128000

    def test_none(self):
        assert _safe_context(None) is None

    def test_zero_rejected(self):
        # A zero context window is nonsense.
        assert _safe_context(0) is None

    def test_negative_rejected(self):
        assert _safe_context(-1) is None

    def test_nan_rejected(self):
        assert _safe_context(float("nan")) is None

    def test_inf_rejected(self):
        assert _safe_context(math.inf) is None

    def test_oversize_clamped(self):
        # Postgres INTEGER would overflow on values this large — clamp to the
        # max rather than rejecting so the model still ends up queryable.
        assert _safe_context(10**12) == 10_000_000


@pytest.fixture
def llm_models_session(db_session):
    """Exercise registry queries against the migrated PostgreSQL schema."""
    yield db_session


class TestNeedsInitialRefresh:
    """When the registry only has seed rows, we need a catalog refresh."""

    def _insert(self, session, *, source: str, model_id: str = "gpt-test") -> None:
        from backend.models.pipelines.llm_models import LLMModel

        session.add(
            LLMModel(
                provider="openai",
                model_id=model_id,
                display_name="Test",
                source=source,
            )
        )
        session.commit()

    def test_true_when_table_empty(self, llm_models_session):
        assert needs_initial_refresh(llm_models_session) is True

    def test_true_when_only_builtin_rows(self, llm_models_session):
        self._insert(llm_models_session, source="builtin", model_id="gpt-a")
        self._insert(llm_models_session, source="builtin", model_id="gpt-b")
        assert needs_initial_refresh(llm_models_session) is True

    def test_false_when_any_fetched_row_exists(self, llm_models_session):
        self._insert(llm_models_session, source="builtin", model_id="gpt-a")
        self._insert(llm_models_session, source="fetched", model_id="gpt-b")
        assert needs_initial_refresh(llm_models_session) is False

    def test_false_when_only_manual_rows_exist(self, llm_models_session):
        # An admin editing any row flips it to "manual" — that alone should
        # suppress the auto-refresh on the next boot.
        self._insert(llm_models_session, source="manual", model_id="gpt-a")
        assert needs_initial_refresh(llm_models_session) is False


class _InlineThread:
    """Fake threading.Thread that runs its target inline, keeping tests sync."""

    def __init__(self, target=None, name=None, daemon=None):
        self._target = target
        self.daemon = daemon
        self.name = name

    def start(self):
        # Must not raise even if target raises; the real thread wraps its
        # body in try/except, but the fake simulates .start() returning
        # immediately without propagating.
        try:
            if self._target is not None:
                self._target()
        except Exception:  # pragma: no cover — target should catch its own
            pass


def _make_mock_session_factory(*, has_non_builtin_row: bool, lock_acquired: bool = True):
    """Build a context-manager session factory backed by MagicMock sessions."""
    fake_row = MagicMock() if has_non_builtin_row else None

    @contextmanager
    def factory():
        session = MagicMock()
        # .first() resolves the needs_initial_refresh query,
        # .scalar() resolves the pg_try_advisory_lock call.
        result = session.exec.return_value
        result.first.return_value = fake_row
        result.scalar.return_value = lock_acquired
        yield session

    return factory


class TestKickInitialRefreshBackground:
    """Background daemon thread behavior of the startup refresh kickoff."""

    def _enable_setting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from backend.config import settings

        monkeypatch.setattr(settings, "scheduled_llm_refresh_enabled", True)

    def test_skipped_when_env_toggle_disabled(self, monkeypatch: pytest.MonkeyPatch):
        """Operators disabling the flag must turn off the startup refresh too."""
        from backend.config import settings

        monkeypatch.setattr(settings, "scheduled_llm_refresh_enabled", False)
        refresh_mock = MagicMock()
        monkeypatch.setattr(registry_mod, "refresh_model_catalog", refresh_mock)
        monkeypatch.setattr("threading.Thread", _InlineThread)

        kick_initial_refresh_background(_make_mock_session_factory(has_non_builtin_row=False))

        refresh_mock.assert_not_called()

    def test_does_not_call_refresh_when_already_refreshed(self, monkeypatch: pytest.MonkeyPatch):
        """If any non-builtin row exists, the thread should not fire."""
        self._enable_setting(monkeypatch)
        refresh_mock = MagicMock()
        monkeypatch.setattr(registry_mod, "refresh_model_catalog", refresh_mock)

        thread_started = {"n": 0}

        class _NoopThread:
            def __init__(self, *args, **kwargs):
                thread_started["n"] += 1

            def start(self):
                pass

        monkeypatch.setattr("threading.Thread", _NoopThread)

        kick_initial_refresh_background(_make_mock_session_factory(has_non_builtin_row=True))

        assert thread_started["n"] == 0
        refresh_mock.assert_not_called()

    def test_starts_thread_and_calls_refresh_when_needed(self, monkeypatch: pytest.MonkeyPatch):
        """If the table only has seed rows, the thread kicks off and calls refresh."""
        self._enable_setting(monkeypatch)
        refresh_mock = MagicMock(return_value={"inserted": 42, "updated": 0})
        monkeypatch.setattr(registry_mod, "refresh_model_catalog", refresh_mock)
        monkeypatch.setattr("threading.Thread", _InlineThread)

        kick_initial_refresh_background(
            _make_mock_session_factory(has_non_builtin_row=False, lock_acquired=True)
        )

        refresh_mock.assert_called_once()

    def test_advisory_lock_contention_skips_refresh(self, monkeypatch: pytest.MonkeyPatch):
        """A second worker whose pg_try_advisory_lock returns False must skip."""
        self._enable_setting(monkeypatch)
        refresh_mock = MagicMock()
        monkeypatch.setattr(registry_mod, "refresh_model_catalog", refresh_mock)
        monkeypatch.setattr("threading.Thread", _InlineThread)

        kick_initial_refresh_background(
            _make_mock_session_factory(has_non_builtin_row=False, lock_acquired=False)
        )

        refresh_mock.assert_not_called()

    def test_swallows_refresh_exceptions(self, monkeypatch: pytest.MonkeyPatch):
        """A GitHub outage must never take down api startup."""
        self._enable_setting(monkeypatch)
        refresh_mock = MagicMock(side_effect=RuntimeError("github unreachable"))
        monkeypatch.setattr(registry_mod, "refresh_model_catalog", refresh_mock)
        monkeypatch.setattr("threading.Thread", _InlineThread)

        # Should return cleanly despite the refresh raising.
        kick_initial_refresh_background(
            _make_mock_session_factory(has_non_builtin_row=False, lock_acquired=True)
        )
        refresh_mock.assert_called_once()
