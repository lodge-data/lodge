"""Integration tests for the LLM-token → usage_events emission
hook.

Exercises the SAVEPOINT-isolated emission inside
:func:`backend.core.ops.token_usage.record_usage`: when
``metering_enabled=true``, two rows land in ``usage_events`` for
input + output tokens; the primary ``TokenUsage`` row is unaffected
by metering failures; zero-quantity legs are skipped.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.ops.token_usage import record_usage
from backend.models.access.users import User
from backend.models.usage.events import UsageEvent
from backend.models.usage.token_usage import TokenUsage
from backend.modules.metering import (
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
)

pytestmark = pytest.mark.integration


@contextmanager
def _metering_on() -> Iterator[None]:
    prior = settings.metering_enabled
    settings.metering_enabled = True
    try:
        yield
    finally:
        settings.metering_enabled = prior


@pytest.fixture(autouse=True)
def _snapshot_usage_events(db_session: Session) -> None:
    db_session.info["prior_usage_event_ids"] = set(db_session.scalars(select(UsageEvent.id)))


def _all_events(session: Session) -> list[UsageEvent]:
    prior = session.info["prior_usage_event_ids"]
    return [event for event in session.scalars(select(UsageEvent)) if event.id not in prior]


def _all_token_usages(session: Session) -> list[TokenUsage]:
    return list(session.scalars(select(TokenUsage)))


class TestEmitsLlmTokenEvents:
    def test_records_two_events_for_full_call(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # Both input and output tokens > 0 → two events emitted.
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=admin_user.id,
                provider="openai",
                model_id="gpt-4",
                input_tokens=120,
                output_tokens=40,
            )
        events = _all_events(db_session)
        assert len(events) == 2
        kinds = {(e.metric, e.quantity) for e in events}
        assert (METRIC_LLM_TOKENS_INPUT, 120) in kinds
        assert (METRIC_LLM_TOKENS_OUTPUT, 40) in kinds
        # Both rows carry the originating user.
        for ev in events:
            assert ev.user_id == admin_user.id

    def test_skips_zero_input(self, db_session: Session) -> None:
        # Output-only call (e.g. a streamed continuation that
        # carries no fresh prompt tokens) → only the output event.
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=0,
                output_tokens=50,
            )
        events = _all_events(db_session)
        assert len(events) == 1
        assert events[0].metric == METRIC_LLM_TOKENS_OUTPUT
        assert events[0].quantity == 50

    def test_skips_zero_output(self, db_session: Session) -> None:
        # Prompt-only metering (e.g. a moderation pre-check that
        # returns no completion tokens) → only the input event.
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="anthropic",
                model_id="claude-opus",
                input_tokens=200,
                output_tokens=0,
            )
        events = _all_events(db_session)
        assert len(events) == 1
        assert events[0].metric == METRIC_LLM_TOKENS_INPUT
        assert events[0].quantity == 200

    def test_skips_both_zero(self, db_session: Session) -> None:
        # Sanity: a no-op metering record produces zero events.
        # (TokenUsage row still lands — the existing record_usage
        # contract allows zero-token rows.)
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=0,
                output_tokens=0,
            )
        assert _all_events(db_session) == []
        # Existing TokenUsage row WAS recorded.
        assert len(_all_token_usages(db_session)) == 1

    def test_details_carry_provider_and_model(self, db_session: Session) -> None:
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4o-mini",
                input_tokens=10,
                output_tokens=5,
            )
        events = _all_events(db_session)
        assert len(events) == 2
        for ev in events:
            assert ev.details is not None
            assert ev.details["provider"] == "openai"
            assert ev.details["model_id"] == "gpt-4o-mini"


class TestDisabledByDefault:
    def test_no_events_when_metering_disabled(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # Default settings has metering_enabled=False; no events
        # land even though the TokenUsage row does.
        record_usage(
            session=db_session,
            user_id=admin_user.id,
            provider="openai",
            model_id="gpt-4",
            input_tokens=100,
            output_tokens=50,
        )
        assert _all_events(db_session) == []
        # The primary record is still tracked.
        usages = _all_token_usages(db_session)
        assert len(usages) == 1
        assert usages[0].input_tokens == 100
        assert usages[0].output_tokens == 50


class TestFailureIsolation:
    def test_metering_failure_preserves_primary_row(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Force the metering helper to raise. The TokenUsage row
        # MUST still commit — billing/cost tracking can survive
        # without the unified metering rows, but losing the cost
        # record is unacceptable.
        import backend.core.ops.token_usage as token_usage_module

        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("simulated metering failure")

        monkeypatch.setattr(token_usage_module, "_emit_token_metering", boom)

        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=42,
                output_tokens=7,
            )

        # Metering events: 0 (suppressed by failure)
        assert _all_events(db_session) == []
        # TokenUsage row: 1 (preserved despite metering crash)
        usages = _all_token_usages(db_session)
        assert len(usages) == 1
        assert usages[0].input_tokens == 42
        assert usages[0].output_tokens == 7

    def test_metering_failure_does_not_leak_partial_events(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # The real ``_emit_token_metering`` writes the input row
        # first and the output row second. Force the second call
        # into the underlying metering ``record_usage`` to raise
        # — the SAVEPOINT rollback must then drop the partial
        # input row that already landed inside the savepoint.
        #
        # Patch at the metering boundary (the external dependency)
        # rather than re-implementing the helper's internals so
        # the test exercises the real ``_emit_token_metering`` flow
        # + real SAVEPOINT behavior, catching regressions in either.
        import backend.modules.metering as metering_pkg
        import backend.modules.metering.service as metering_service

        original_record = metering_service.record_usage
        call_count = {"n": 0}

        def first_call_passes_then_crash(*args: object, **kwargs: object) -> object:
            call_count["n"] += 1
            if call_count["n"] >= 2:
                raise RuntimeError("simulated mid-emission crash")
            return original_record(*args, **kwargs)  # type: ignore[arg-type]

        # ``_emit_token_metering`` lazy-imports ``record_usage``
        # from ``backend.modules.metering``, which re-exports the
        # symbol from ``service``. Patch both so the import in
        # the helper resolves to the wrapped version regardless
        # of which path the lazy import takes.
        monkeypatch.setattr(metering_service, "record_usage", first_call_passes_then_crash)
        monkeypatch.setattr(metering_pkg, "record_usage", first_call_passes_then_crash)

        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=33,
                output_tokens=11,
            )

        # Two metering attempts: first succeeded into the savepoint,
        # second crashed → SAVEPOINT rollback discarded both legs.
        assert call_count["n"] == 2
        assert _all_events(db_session) == []
        # TokenUsage row preserved.
        assert len(_all_token_usages(db_session)) == 1


class TestNegativeQuantityGuard:
    def test_negative_input_tokens_emits_no_events(self, db_session: Session) -> None:
        # The usage_events schema permits negative quantity for
        # operator corrections via direct DB writes. The LLM hook
        # MUST refuse — a negative value reaching here means an
        # upstream SDK bug, and propagating it would under-bill
        # the tenant.
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=-50,
                output_tokens=100,
            )
        # Both legs suppressed even though output is positive — a
        # negative on either side signals a corrupt accounting
        # record, refuse the whole row.
        assert _all_events(db_session) == []
        # TokenUsage row still landed (the cost-of-record table
        # has its own truth handling).
        assert len(_all_token_usages(db_session)) == 1

    def test_negative_output_tokens_emits_no_events(self, db_session: Session) -> None:
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=100,
                output_tokens=-1,
            )
        assert _all_events(db_session) == []
        assert len(_all_token_usages(db_session)) == 1


class TestQuantityCorrectness:
    def test_quantity_matches_token_count_not_cost(self, db_session: Session) -> None:
        # ``quantity`` is the token count, NOT the cost. Cost is
        # tracked in the TokenUsage row. SUM(quantity) over the
        # ``llm_tokens_*`` metric gives total tokens; dashboards
        # convert to cost via per-model pricing.
        with _metering_on():
            record_usage(
                session=db_session,
                user_id=None,
                provider="openai",
                model_id="gpt-4",
                input_tokens=1000,
                output_tokens=250,
            )
        events = _all_events(db_session)
        input_event = next(e for e in events if e.metric == METRIC_LLM_TOKENS_INPUT)
        output_event = next(e for e in events if e.metric == METRIC_LLM_TOKENS_OUTPUT)
        assert input_event.quantity == 1000
        assert output_event.quantity == 250
