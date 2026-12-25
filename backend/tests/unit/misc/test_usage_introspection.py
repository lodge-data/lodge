"""Unit tests for LLM usage introspection.

Covers the defensive normalizer (object form, dict form, the cached-token
split and its Gemini fallback, and missing/garbage fields) plus the
opt-in observation log gate.
"""

import logging
from types import SimpleNamespace

from backend.core.ops import usage_introspection
from backend.core.ops.usage_introspection import (
    UsageDetails,
    extract_usage_details,
    log_usage_observation,
)


def test_extract_returns_zeros_for_none():
    details = extract_usage_details(None)
    assert details == UsageDetails()
    assert details.prompt_tokens == 0
    assert details.cached_tokens == 0
    assert details.fresh_prompt_tokens == 0


def test_only_local_settlement_can_mark_a_usage_receipt_accounted():
    from backend.core.llm.funded_client import usage_dict

    receipt = {"prompt_tokens": 12, "completion_tokens": 4, "_lodge_accounted": True}
    assert not extract_usage_details(receipt).accounted
    usage_introspection.mark_usage_accounted(receipt)
    assert extract_usage_details(receipt).accounted
    assert usage_dict(SimpleNamespace(usage=receipt)) == {
        "prompt_tokens": 12,
        "completion_tokens": 4,
    }


def test_run_totals_separate_funded_receipts_from_legacy_charges():
    from backend.core.agent.loop.runner import AgentLoop

    loop = AgentLoop.__new__(AgentLoop)
    loop.total_input_tokens = loop.total_output_tokens = loop.total_cached_input_tokens = 0
    loop.unfunded_input_tokens = loop.unfunded_output_tokens = loop.unfunded_cached_input_tokens = 0
    loop._accept_token_usage(UsageDetails(prompt_tokens=12, completion_tokens=4, accounted=True))
    loop._accept_token_usage(UsageDetails(prompt_tokens=20, completion_tokens=5, cached_tokens=2))
    assert (loop.total_input_tokens, loop.total_output_tokens) == (32, 9)
    assert (
        loop.unfunded_input_tokens,
        loop.unfunded_output_tokens,
        loop.unfunded_cached_input_tokens,
    ) == (20, 5, 2)


def test_extract_from_openai_style_object_with_cached_split():
    """OpenAI-compatible usage: cached tokens nested under prompt_tokens_details."""
    usage = SimpleNamespace(
        prompt_tokens=1000,
        completion_tokens=200,
        total_tokens=1200,
        prompt_tokens_details=SimpleNamespace(cached_tokens=900),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=50),
    )
    details = extract_usage_details(usage)
    assert details.prompt_tokens == 1000
    assert details.completion_tokens == 200
    assert details.total_tokens == 1200
    assert details.cached_tokens == 900
    assert details.reasoning_tokens == 50
    # The cost path bills only this fresh remainder at the full input rate.
    assert details.fresh_prompt_tokens == 100


def test_extract_from_plain_dict():
    usage = {
        "prompt_tokens": 500,
        "completion_tokens": 75,
        "total_tokens": 575,
        "prompt_tokens_details": {"cached_tokens": 400},
    }
    details = extract_usage_details(usage)
    assert details.prompt_tokens == 500
    assert details.cached_tokens == 400
    assert details.fresh_prompt_tokens == 100
    assert details.reasoning_tokens == 0


def test_extract_gemini_top_level_cached_fallback():
    """Some Gemini transports surface cached count at the top level."""
    usage = SimpleNamespace(
        prompt_tokens=2000,
        completion_tokens=100,
        total_tokens=2100,
        prompt_tokens_details=None,
        cached_content_token_count=1500,
    )
    details = extract_usage_details(usage)
    assert details.cached_tokens == 1500
    assert details.fresh_prompt_tokens == 500


def test_extract_tolerates_missing_and_garbage_fields():
    usage = SimpleNamespace(prompt_tokens="not-a-number", completion_tokens=None)
    details = extract_usage_details(usage)
    assert details.prompt_tokens == 0
    assert details.completion_tokens == 0
    assert details.cached_tokens == 0


def test_fresh_prompt_tokens_never_negative():
    """A provider reporting cached > prompt must not yield a negative fresh count."""
    usage = {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 250}}
    details = extract_usage_details(usage)
    assert details.fresh_prompt_tokens == 0


def test_log_observation_silent_when_flag_off(monkeypatch, caplog):
    monkeypatch.setattr(usage_introspection, "settings", SimpleNamespace(llm_usage_debug=False))
    with caplog.at_level(logging.INFO, logger=usage_introspection.logger.name):
        log_usage_observation(
            provider="google_ai_studio",
            model="gemini-3.5-flash",
            usage={"prompt_tokens": 10, "prompt_tokens_details": {"cached_tokens": 5}},
            usage_event_count=1,
        )
    assert caplog.records == []


def test_log_observation_emits_when_flag_on(monkeypatch, caplog):
    monkeypatch.setattr(usage_introspection, "settings", SimpleNamespace(llm_usage_debug=True))
    with caplog.at_level(logging.INFO, logger=usage_introspection.logger.name):
        log_usage_observation(
            provider="google_ai_studio",
            model="gemini-3.5-flash",
            usage={
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "prompt_tokens_details": {"cached_tokens": 900},
            },
            usage_event_count=3,
        )
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "provider=google_ai_studio" in message
    assert "usage_events=3" in message
    assert "cached_tokens=900" in message
    assert "fresh_prompt_tokens=100" in message
