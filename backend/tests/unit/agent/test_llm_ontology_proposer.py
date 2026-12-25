"""Unit tests for the LLM-backed ontology mapping proposer."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.llm_proposers.service as llm_proposer
from backend.models.tables.data_tables import DataTable
from backend.tests.unit.agent.llm_ontology_proposer_test_helpers import (
    _COINGECKO_COLUMNS,
    _datatable,
    _profile,
    _stub_agent,
    _stub_complete,
    _stub_read_rows,
)

pytestmark = pytest.mark.unit


def test_returns_none_when_agent_base_url_is_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SSRF guard: an admin who set the agent's ``base_url`` to a
    loopback / private IP would otherwise leak the prompt's sample
    rows on every proposal. The proposer must reject before any
    network call leaves the process."""

    class _BadAgent:
        api_key = "sk-test-sentinel-do-not-use"
        base_url = "http://127.0.0.1:9999/v1"
        model = "gpt-test"
        provider = "openai"

    monkeypatch.setattr(llm_proposer, "_get_agent", lambda _session: _BadAgent())
    # Should NOT call read_rows or _complete -- the URL guard fires
    # first. Set both to raise to make a regression loud.
    monkeypatch.setattr(
        llm_proposer,
        "read_rows",
        lambda *a, **kw: pytest.fail("read_rows must not run when base_url is rejected"),
    )

    async def _fail_complete(*, agent: Any, prompt: str) -> str:
        pytest.fail("_complete must not run when base_url is rejected")

    monkeypatch.setattr(llm_proposer, "_complete", _fail_complete)

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None and reason != ""


def test_returns_none_when_no_agent_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fallback path that fires on dev / unconfigured tenants. No
    agent must short-circuit before a network call is attempted."""

    def raise_no_agent(_session: Session) -> Any:
        raise llm_proposer._NoAgentError("no agent")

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
    assert reason is not None and reason != ""


def test_returns_none_when_read_rows_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """A profiler that can't read sample rows must not crash the call;
    the LLM proposer logs and falls back."""
    _stub_agent(monkeypatch)

    def raise_read(_session: Session, _datatable: DataTable, **_kwargs: Any) -> Any:
        raise RuntimeError("boom: parquet missing")

    monkeypatch.setattr(llm_proposer, "read_rows", raise_read)

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None and reason != ""


def test_returns_none_when_completion_returns_nonjson(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin", "price": 50000}])
    _stub_complete(monkeypatch, "Sorry, I can't help with that.")

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None and reason != ""


def test_returns_none_when_completion_returns_array(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A response that's valid JSON but not an object must be rejected
    -- proceeding would crash the validator."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(monkeypatch, '["foo", "bar"]')

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=[],
        )
    )
    assert config is None
    assert reason is not None and reason != ""


def test_returns_none_when_required_keys_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    # Missing identity_columns / property_mappings.
    _stub_complete(
        monkeypatch,
        '{"entity_type": "x", "display_name": "X", "name_column": null}',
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
    assert reason is not None and reason != ""


def test_returns_none_when_identity_column_not_in_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The LLM hallucinated an identity column -- approving this would
    crash materialization at SQL-binding time. Reject it."""
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        """
        {
          "entity_type": "crypto_observation",
          "display_name": "Crypto Observation",
          "identity_columns": ["coin_id", "definitely_not_a_real_column"],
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
    assert reason is not None and reason != ""


def test_returns_none_when_property_type_not_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    _stub_read_rows(monkeypatch, [{"coin_id": "bitcoin"}])
    _stub_complete(
        monkeypatch,
        """
        {
          "entity_type": "crypto_observation",
          "display_name": "Crypto Observation",
          "identity_columns": ["coin_id"],
          "name_column": null,
          "property_mappings": [
            {"property": "price", "column": "price", "type": "freeform_blob"}
          ]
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
    assert reason is not None and reason != ""


def test_returns_normalised_mapping_on_happy_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A coherent response gets returned with: snake_case slugs on the
    entity type, the LLM-supplied identity / properties preserved,
    duplicate identity-as-property entries dropped, schema_fingerprint
    pinned to the profile's, relationship_mappings forced to []."""
    _stub_agent(monkeypatch)
    _stub_read_rows(
        monkeypatch,
        [
            {
                "coin_id": "bitcoin",
                "timestamp": "2026-05-08T12:00:00Z",
                "vs_currency": "usd",
                "price": 65000.0,
            }
        ],
    )
    _stub_complete(
        monkeypatch,
        """
        {
          "entity_type": "Crypto Observation",
          "display_name": "Crypto Price Observation",
          "identity_columns": ["coin_id", "timestamp"],
          "name_column": "vs_currency",
          "property_mappings": [
            {"property": "coin_id", "column": "coin_id", "type": "string"},
            {"property": "Price", "column": "price", "type": "number"},
            {"property": "market_cap", "column": "market_cap", "type": "number"}
          ]
        }
        """,
    )

    config, reason = asyncio.run(
        llm_proposer.propose_mapping_via_llm(
            session=None,  # type: ignore[arg-type]
            datatable=_datatable(),
            profile=_profile(_COINGECKO_COLUMNS),
            existing_entity_types=["existing_type_a"],
        )
    )
    assert config is not None
    assert reason is None
    assert config["entity_type"] == "crypto_observation"
    assert config["display_name"] == "Crypto Price Observation"
    assert config["identity_columns"] == ["coin_id", "timestamp"]
    assert config["name_column"] == "vs_currency"
    # ``coin_id`` was both an identity column and listed as a property
    # -- the validator drops the duplicate without failing.
    assert {p["column"] for p in config["property_mappings"]} == {"price", "market_cap"}
    # ``Price`` was provided in mixed case; the validator slugs it.
    price_prop = next(p for p in config["property_mappings"] if p["column"] == "price")
    assert price_prop["property"] == "price"
    # Relationships are deliberately deferred to the rule proposer.
    assert config["relationship_mappings"] == []
    # schema_fingerprint pinned so a future stale-schema check has the
    # right baseline.
    assert config["schema_fingerprint"] == "fp-pin"
