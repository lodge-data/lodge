"""Shared fakes for LLM-judge adjudication tests.

One fake client + one patch helper, used by every judge test instead of
per-file copies. ``outcome_for`` receives the rendered pair prompt and returns
``(outcome, confidence)`` - or raises, which models a provider failure for
that call, so failure-policy tests reuse the same client.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest


def entity(name: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        canonical_name=name,
        entity_type="organization",
        aliases=[name],
        properties={},
        context_summary=f"context for {name}",
    )


def pair_key(a: SimpleNamespace, b: SimpleNamespace) -> str:
    return f"{a.id}:{b.id}"


class FakeClient:
    """Returns a JSON outcome; ``outcome_for`` maps a rendered prompt to an
    ``(outcome, confidence)`` pair so one client can answer differently per
    pair - or raises to model a provider failure for that call."""

    def __init__(self, outcome_for) -> None:
        self._outcome_for = outcome_for
        self.calls = 0

        class _Completions:
            def create(_self, *, model, messages, **kwargs):
                self.calls += 1
                packet = json.loads(messages[-1]["content"])
                entities = {row["id"]: row for row in packet["entities"]}
                decisions = []
                for pair in packet["pairs"]:
                    prompt = json.dumps(
                        {
                            "left": entities[pair["left_id"]],
                            "right": entities[pair["right_id"]],
                        }
                    )
                    outcome, confidence = self._outcome_for(prompt)
                    decisions.append(
                        {
                            "pair_key": pair["pair_key"],
                            "outcome": outcome,
                            "confidence": confidence,
                            "rationale": "x",
                        }
                    )
                content = json.dumps({"decisions": decisions})
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
                )

        self.chat = SimpleNamespace(completions=_Completions())


def patch_llm(monkeypatch: pytest.MonkeyPatch, client) -> None:
    agent = SimpleNamespace(
        api_key="k",
        base_url="https://chatgpt.com/backend-api/codex",
        model="gpt-5.3-codex",
        provider="chatgpt_codex",
    )

    def _exact_model(_session, model_id: str, **_kwargs):
        if model_id != agent.model:
            raise RuntimeError(f"Selected Codex model {model_id!r} is not registered.")
        return agent

    monkeypatch.setattr("backend.core.llm.dispatch.get_agent_for_model", _exact_model)
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_preferred_codex_agent", lambda _session: agent
    )
    monkeypatch.setattr(
        "backend.core.llm.client.make_sync_chat_client", lambda _agent, **_kw: client
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda *_a, **_k: None,
    )
