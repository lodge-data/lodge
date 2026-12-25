"""Unit tests for the token usage module.

Covers the pure helpers: cost computation, start-of-month cutoff, and
the dataclass shapes. Database-touching helpers (record_usage,
list_user_usage) are exercised via the API integration tier. Spend
refusal moved to backend.core.ops.spend_gate; see test_spend_gate.py.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from unittest.mock import MagicMock

import pytest

from backend.core.ops.token_usage import (
    UsageSummary,
    UserUsageRow,
    _compute_cost,
    _start_of_month,
)

pytestmark = pytest.mark.unit


def _fake_model(
    input_price: Optional[float],
    output_price: Optional[float],
    cached_price: Optional[float] = None,
):
    """Return a tiny stand-in for an LLMModel with just the price fields."""
    model = MagicMock()
    model.input_price_per_1m = input_price
    model.output_price_per_1m = output_price
    model.cached_input_price_per_1m = cached_price
    return model


class TestComputeCost:
    def test_zero_tokens_returns_zero(self):
        model = _fake_model(5.0, 15.0)
        assert _compute_cost(model, 0, 0) == (0.0, 0.0)

    def test_exact_million_tokens(self):
        model = _fake_model(5.0, 15.0)
        input_cost, output_cost = _compute_cost(model, 1_000_000, 1_000_000)
        assert input_cost == 5.0
        assert output_cost == 15.0

    def test_partial_tokens(self):
        model = _fake_model(3.0, 6.0)
        input_cost, output_cost = _compute_cost(model, 500_000, 250_000)
        assert input_cost == 1.5
        assert output_cost == 1.5

    def test_missing_model_returns_zero(self):
        assert _compute_cost(None, 1000, 1000) == (0.0, 0.0)

    def test_missing_input_price_returns_zero_input(self):
        model = _fake_model(None, 10.0)
        input_cost, output_cost = _compute_cost(model, 1_000_000, 1_000_000)
        assert input_cost == 0.0
        assert output_cost == 10.0

    def test_missing_output_price_returns_zero_output(self):
        model = _fake_model(3.0, None)
        input_cost, output_cost = _compute_cost(model, 1_000_000, 1_000_000)
        assert input_cost == 3.0
        assert output_cost == 0.0

    def test_cached_tokens_billed_at_cached_rate(self):
        # Gemini 3.5 Flash: $1.50/1M fresh, $0.15/1M cached.
        model = _fake_model(1.50, 9.00, cached_price=0.15)
        input_cost, _ = _compute_cost(model, 1_000_000, 0, cached_input_tokens=1_000_000)
        assert input_cost == pytest.approx(0.15)

    def test_mixed_fresh_and_cached(self):
        model = _fake_model(1.50, 9.00, cached_price=0.15)
        input_cost, _ = _compute_cost(model, 1_000_000, 0, cached_input_tokens=400_000)
        # 600k fresh @ $1.50/1M + 400k cached @ $0.15/1M = 0.90 + 0.06
        assert input_cost == pytest.approx(0.96)

    def test_no_cached_rate_falls_back_to_full_input_rate(self):
        # cached_price=None -> cached tokens bill at the input rate (no discount).
        model = _fake_model(1.50, 9.00, cached_price=None)
        input_cost, _ = _compute_cost(model, 1_000_000, 0, cached_input_tokens=500_000)
        assert input_cost == pytest.approx(1.50)

    def test_cached_tokens_clamped_to_input(self):
        # A provider over-reporting cached > input must not go negative.
        model = _fake_model(1.50, 9.00, cached_price=0.15)
        input_cost, _ = _compute_cost(model, 1_000, 0, cached_input_tokens=5_000)
        # All 1000 input tokens treated as cached: 1000 @ $0.15/1M.
        assert input_cost == pytest.approx(1_000 / 1_000_000 * 0.15)

    def test_cached_default_zero_matches_legacy(self):
        # Omitting cached_input_tokens reproduces the pre-cache behavior.
        model = _fake_model(1.50, 9.00, cached_price=0.15)
        assert _compute_cost(model, 1_000_000, 0)[0] == pytest.approx(1.50)


class TestStartOfMonth:
    def test_first_of_month(self):
        now = datetime(2026, 4, 1, 12, 0, 0, tzinfo=timezone.utc)
        result = _start_of_month(now)
        assert result == datetime(2026, 4, 1, 0, 0, 0, tzinfo=timezone.utc)

    def test_middle_of_month(self):
        now = datetime(2026, 4, 15, 12, 30, 45, tzinfo=timezone.utc)
        result = _start_of_month(now)
        assert result == datetime(2026, 4, 1, 0, 0, 0, tzinfo=timezone.utc)

    def test_last_second_of_month(self):
        now = datetime(2026, 4, 30, 23, 59, 59, tzinfo=timezone.utc)
        result = _start_of_month(now)
        assert result == datetime(2026, 4, 1, 0, 0, 0, tzinfo=timezone.utc)

    def test_timezone_preserved(self):
        now = datetime(2026, 4, 15, tzinfo=timezone.utc)
        assert _start_of_month(now).tzinfo == timezone.utc


class TestDataclasses:
    def test_usage_summary_frozen(self):
        summary = UsageSummary(
            call_count=10,
            total_input_tokens=1000,
            total_output_tokens=500,
            total_cost_usd=0.15,
        )
        with pytest.raises((AttributeError, TypeError)):
            summary.call_count = 20  # type: ignore[misc]

    def test_user_usage_row_frozen(self):
        row = UserUsageRow(
            user_id=None,
            user_email="alice@example.org",
            call_count=5,
            total_input_tokens=1000,
            total_output_tokens=500,
            total_cost_usd=0.10,
        )
        with pytest.raises((AttributeError, TypeError)):
            row.call_count = 10  # type: ignore[misc]
