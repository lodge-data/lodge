"""A seeded Codex generation must be reachable, not just enabled."""

from __future__ import annotations

import pytest

from backend.core.llm.dispatch import _preferred_available_agent_model
from backend.core.llm.seed_models import SEED_MODELS


class _Row:
    def __init__(self, model_id: str, *, supports_vision: bool = True) -> None:
        self.model_id = model_id
        self.provider = "chatgpt_codex"
        self.enabled = True
        self.supports_tools = True
        self.supports_vision = supports_vision


def _seeded_codex_model_ids() -> list[str]:
    return [
        entry["model_id"]
        for entry in SEED_MODELS
        if entry.get("provider") == "chatgpt_codex" and entry.get("supports_tools")
    ]


@pytest.mark.parametrize("model_id", _seeded_codex_model_ids())
def test_every_seeded_codex_model_is_ranked(monkeypatch, model_id: str) -> None:
    """An unranked model sorts to 100 and loses to every ranked older one.

    That is how the 5.6 family came to be seeded, enabled, and never selected:
    resolution adjudication asked for the best Codex agent and silently got 5.5.
    """

    rows = [_Row(mid) for mid in _seeded_codex_model_ids()]
    monkeypatch.setattr(
        "backend.core.llm.dispatch.model_is_available", lambda row: row.model_id == model_id
    )

    class _Result:
        def __init__(self, items):
            self._items = items

        def all(self):
            return self._items

    class _Session:
        def exec(self, _stmt):  # noqa: ANN001
            return _Result(rows)

    chosen = _preferred_available_agent_model(_Session())
    assert chosen is not None
    assert chosen.model_id == model_id


def test_newest_generation_wins_when_all_are_available(monkeypatch) -> None:
    rows = [_Row(mid) for mid in _seeded_codex_model_ids()]
    monkeypatch.setattr("backend.core.llm.dispatch.model_is_available", lambda _row: True)

    class _Result:
        def __init__(self, items):
            self._items = items

        def all(self):
            return self._items

    class _Session:
        def exec(self, _stmt):  # noqa: ANN001
            return _Result(rows)

    chosen = _preferred_available_agent_model(_Session())
    assert chosen is not None
    assert chosen.model_id == "gpt-6.3-astra"


def test_unseeded_future_generation_automatically_beats_older_generations() -> None:
    from backend.core.llm.dispatch import preferred_codex_agent_row

    rows = [
        _Row("gpt-5.6-luna"),
        _Row("gpt-6.3-astra"),
        _Row("gpt-7.1-sol"),
    ]
    chosen = preferred_codex_agent_row(rows)
    assert chosen is not None
    assert chosen.model_id == "gpt-7.1-sol"
