"""Fallback reason coverage for the LLM ontology proposer."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.llm_proposers.service as llm_proposer
from backend.tests.unit.agent.llm_ontology_proposer_test_helpers import (
    _COINGECKO_COLUMNS,
    _datatable,
    _profile,
    _stub_agent,
    _stub_complete,
    _stub_read_rows,
)

pytestmark = pytest.mark.unit


def test_fallback_reason_names_the_hallucinated_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hallucinated identity column produces a reason string that
    names the offending column. Pinning this so a future refactor
    doesn't silently downgrade the message to "AI proposal failed"
    -- operators reading it on the dashboard need the column name to
    fix the prompt or pick a different model."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        """
        {
          "entity_type": "crypto_observation",
          "display_name": "Crypto Observation",
          "identity_columns": ["coin_id", "this_column_does_not_exist"],
          "name_column": null,
          "property_mappings": []
        }
        """,
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None
    # The exact column name must appear so an operator can act on it.
    assert "this_column_does_not_exist" in reason


def test_fallback_reason_redacts_api_key_shaped_substrings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provider SDK exceptions sometimes echo the request body or
    headers verbatim, including tokens like ``sk-abc123...``. The
    fallback reason lands in JSONB and is admin-readable; redacting
    at write time means an accidental key echo doesn't stick around
    in the proposal history."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])

    async def fake_complete(*, agent: Any, prompt: str) -> str:
        # Simulate openai-python AuthenticationError text -- this is
        # the exact shape that has historically leaked keys.
        raise RuntimeError(
            "Error code: 401 - Incorrect API key provided: sk-proj-abc123def456ghi789jkl012mno345"
        )

    monkeypatch.setattr(llm_proposer, "_complete", fake_complete)

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None
    # The literal key must NOT appear; the redaction marker must.
    assert "sk-proj-abc123def456ghi789jkl012mno345" not in reason
    assert "<redacted>" in reason
    # The exception class name and the operator-actionable "401"
    # signal should still come through so the message is useful.
    assert "RuntimeError" in reason
    assert "401" in reason


def test_fallback_reason_says_no_agent_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The most common fallback (no LLM agent configured in dev) must
    produce a reason that names the cause -- not a generic 'AI
    proposal failed.' Operators with a configured agent who see this
    reason know the agent isn't loading correctly; operators without
    one know they need to set one up."""

    def raise_no_agent(_session: Session) -> Any:
        raise llm_proposer._NoAgentError("nothing in settings")

    monkeypatch.setattr(llm_proposer, "_get_agent", raise_no_agent)

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None
    assert "no active llm agent" in reason.lower()
