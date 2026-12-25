"""Seed supplements price rows a provider catalog left unpriced, and touch nothing else."""

from __future__ import annotations

import pytest

from backend.core.llm import registry_store
from backend.core.llm.seed_models import SEED_MODELS
from backend.models.pipelines.llm_models import LLMModel

pytestmark = pytest.mark.unit

SEED = next(s for s in SEED_MODELS if s["model_id"] == "text-embedding-3-small")


class _Session:
    def __init__(self) -> None:
        self.added: list[LLMModel] = []
        self.commits = 0

    def add(self, row: LLMModel) -> None:
        self.added.append(row)

    def commit(self) -> None:
        self.commits += 1


def _apply(monkeypatch, row: LLMModel) -> _Session:
    session = _Session()
    monkeypatch.setattr(registry_store, "SEED_MODELS", [SEED])
    monkeypatch.setattr(registry_store, "find_by_provider_and_id", lambda s, p, m: row)
    assert registry_store.apply_seed_supplements(session) == 0
    return session


def _row(source: str, **prices) -> LLMModel:
    return LLMModel(
        provider="openai",
        model_id="text-embedding-3-small",
        display_name="fetched name",
        source=source,
        supports_embedding=True,
        **prices,
    )


def test_an_unpriced_fetched_row_takes_the_seed_price(monkeypatch) -> None:
    row = _row("fetched")
    session = _apply(monkeypatch, row)
    assert row.input_price_per_1m == SEED["input_price_per_1m"] == 0.02
    assert row.output_price_per_1m == SEED["output_price_per_1m"]
    assert row.display_name == "fetched name"
    assert session.added == [row] and session.commits == 1


def test_an_upstream_price_wins_over_the_seed(monkeypatch) -> None:
    row = _row("fetched", input_price_per_1m=0.03, output_price_per_1m=0.0)
    session = _apply(monkeypatch, row)
    assert row.input_price_per_1m == 0.03
    assert session.added == [] and session.commits == 0


def test_a_manual_row_is_never_repriced(monkeypatch) -> None:
    row = _row("manual")
    session = _apply(monkeypatch, row)
    assert row.input_price_per_1m is None
    assert session.added == [] and session.commits == 0
