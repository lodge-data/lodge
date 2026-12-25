"""Tests for the record_usage_background helper.

Background LLM call sites (embeddings, entity extraction, dedup) need
to meter their usage without threading a session through every function
signature. The helper in backend/core/ops/token_usage.py uses a
module-level registered session factory so any call site can fire a
usage record without plumbing.

These tests run against a real in-memory SQLite session backed by the
actual TokenUsage / LLMModel tables, so a refactor that changed the
shape of the SQL write would fail loudly instead of silently passing a
mock.
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlmodel import Session, create_engine, select

import backend.core.ops.token_usage as usage_mod
from backend.core.ops.token_usage import (
    configure_session_factory,
    record_usage_background,
)
from backend.models.pipelines.llm_models import LLMModel
from backend.models.usage.token_usage import TokenUsage

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def reset_factory():
    """Start each test with no registered factory, restore after."""
    saved = usage_mod._background_session_factory
    usage_mod._background_session_factory = None
    yield
    usage_mod._background_session_factory = saved


@pytest.fixture
def session_factory():
    """Real in-memory SQLite session factory scoped to token_usage + llm_models.

    Creating a fresh engine per test keeps each test isolated — the
    TokenUsage rows written by one test don't leak into another.
    """
    engine = create_engine("sqlite:///:memory:")
    # Create only these tables, without unrelated PostgreSQL metadata hooks
    # registered by other test modules during collection.
    TokenUsage.__table__.create(engine)
    LLMModel.__table__.create(engine)

    @contextmanager
    def factory():
        with Session(engine) as session:
            yield session

    yield factory
    engine.dispose()


class TestConfigureSessionFactory:
    def test_registers_factory(self):
        def fake():
            pass

        configure_session_factory(fake)
        assert usage_mod._background_session_factory is fake

    def test_overwrites_previous_registration(self):
        def first():
            pass

        def second():
            pass

        configure_session_factory(first)
        configure_session_factory(second)
        assert usage_mod._background_session_factory is second


class TestRecordUsageBackgroundNoFactory:
    """Without a factory, the helper must silently do nothing.

    This lets call sites invoke it unconditionally; tests and dev
    harnesses that don't bootstrap a DB still work.
    """

    def test_returns_without_error(self):
        # Must not raise, must not attempt to open a session
        record_usage_background(
            provider="openai",
            model_id="gpt-4o-mini",
            input_tokens=100,
            output_tokens=50,
        )


class TestRecordUsageBackgroundWithFactory:
    def _count_rows(self, session_factory) -> int:
        with session_factory() as session:
            return len(session.execute(select(TokenUsage)).all())

    def _get_only_row(self, session_factory) -> TokenUsage:
        with session_factory() as session:
            rows = session.execute(select(TokenUsage)).scalars().all()
            assert len(rows) == 1, f"expected exactly 1 row, got {len(rows)}"
            return rows[0]

    def test_noop_when_both_token_counts_zero(self, session_factory):
        """An LLM call that produced no usage info should not write a zero row."""
        configure_session_factory(session_factory)

        record_usage_background(
            provider="openai",
            model_id="gpt-4o-mini",
            input_tokens=0,
            output_tokens=0,
        )

        assert self._count_rows(session_factory) == 0

    def test_writes_row_with_zero_cost_when_model_not_in_registry(self, session_factory):
        """No LLMModel row means we still record tokens with zero cost."""
        configure_session_factory(session_factory)

        record_usage_background(
            provider="openai",
            model_id="text-embedding-3-small",
            input_tokens=1500,
            output_tokens=0,
        )

        row = self._get_only_row(session_factory)
        assert row.provider == "openai"
        assert row.model_id == "text-embedding-3-small"
        assert row.input_tokens == 1500
        assert row.output_tokens == 0
        assert row.user_id is None  # background path is unattributed
        assert row.total_cost_usd == 0.0  # no matching LLMModel row

    def test_writes_row_with_computed_cost_when_model_registered(self, session_factory):
        """If the model has pricing in the registry, cost is computed."""
        configure_session_factory(session_factory)

        # Seed a matching LLMModel row with known pricing
        with session_factory() as session:
            session.add(
                LLMModel(
                    provider="openai",
                    model_id="gpt-4o-mini",
                    display_name="GPT-4o mini",
                    input_price_per_1m=0.15,
                    output_price_per_1m=0.60,
                )
            )
            session.commit()

        record_usage_background(
            provider="openai",
            model_id="gpt-4o-mini",
            input_tokens=1_000_000,
            output_tokens=500_000,
        )

        row = self._get_only_row(session_factory)
        assert row.input_tokens == 1_000_000
        assert row.output_tokens == 500_000
        # 1M input * $0.15/1M + 500K output * $0.60/1M = 0.15 + 0.30 = 0.45
        assert round(row.total_cost_usd, 4) == 0.45

    def test_swallows_factory_exceptions(self):
        """Usage accounting failures must never break the caller's primary op."""

        def broken_factory():
            raise RuntimeError("db down")

        configure_session_factory(broken_factory)

        # Must not raise
        record_usage_background(
            provider="openai",
            model_id="gpt-4o-mini",
            input_tokens=100,
            output_tokens=50,
        )
