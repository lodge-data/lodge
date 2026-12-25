"""Shared fixtures for LLM ontology proposer tests."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

import backend.modules.ontology.llm_proposers.service as llm_proposer
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile


def _profile(columns: list[dict[str, Any]]) -> TabularOntologyProfile:
    return TabularOntologyProfile(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        source_transaction_id=None,
        schema_fingerprint="fp-pin",
        profile_fingerprint="fp-pin",
        row_count=100,
        column_profiles=columns,
        candidate_keys=[],
        candidate_relationships=[],
        warnings=[],
    )


def _datatable() -> DataTable:
    return DataTable(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        display_name="bitcoin_market_chart",
        pg_table_name="dt_bitcoin",
        columns=[],
    )


_COINGECKO_COLUMNS = [
    {"name": "coin_id", "property_type": "string"},
    {"name": "timestamp", "property_type": "datetime"},
    {"name": "datetime", "property_type": "string"},
    {"name": "vs_currency", "property_type": "string"},
    {"name": "price", "property_type": "number"},
    {"name": "market_cap", "property_type": "number"},
    {"name": "total_volume", "property_type": "number"},
]


def _stub_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeAgent:
        api_key = "sk-test-sentinel-do-not-use"
        base_url = None
        model = "gpt-test"
        provider = "openai"

    monkeypatch.setattr(llm_proposer, "_get_agent", lambda _session: _FakeAgent())


def _stub_read_rows(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> None:
    class _FakeResult:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self.rows = rows
            self.columns: list[Any] = []
            self.source = "transaction"

    monkeypatch.setattr(
        llm_proposer,
        "read_rows",
        lambda _session, _datatable, **_kwargs: _FakeResult(rows),
    )


def _stub_complete(monkeypatch: pytest.MonkeyPatch, response: str) -> None:
    async def fake_complete(*, agent: Any, prompt: str) -> str:
        del agent, prompt
        return response

    monkeypatch.setattr(llm_proposer, "_complete", fake_complete)
