"""LLM-judge adjudicator: the configured chat LLM as the M3 multi-outcome stand-in.

The chat client / agent are faked so the five-outcome dispatch, the no-agent
fallback, and per-pair failure handling are tested without a live LLM."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.modules.ontology.identity_resolution.candidates import scoring_backends as sb
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    run_llm_judge_pair_scores,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    SPECIALIZATION_LEFT_TO_RIGHT,
    SPECIALIZATION_RIGHT_TO_LEFT,
)
from backend.tests.unit.agent.llm_judge_test_helpers import (
    FakeClient as _FakeClient,
)
from backend.tests.unit.agent.llm_judge_test_helpers import (
    entity as _entity,
)
from backend.tests.unit.agent.llm_judge_test_helpers import (
    pair_key as _pair_key,
)
from backend.tests.unit.agent.llm_judge_test_helpers import (
    patch_llm as _patch_llm,
)

pytestmark = pytest.mark.unit





def test_judge_emits_each_of_the_five_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    same_a, same_b = _entity("Acme Corporation"), _entity("Acme Corp")
    diff_a, diff_b = _entity("Globex"), _entity("Initech")
    child, parent = _entity("Holy Spirit Parish Stevens Point"), _entity("Holy Spirit Parish")
    parent2, child2 = _entity("Auburn"), _entity("Auburn College of Education")
    unsure_a, unsure_b = _entity("Node"), _entity("Vertex")

    same_key = _pair_key(same_a, same_b)
    diff_key = _pair_key(diff_a, diff_b)
    ltr_key = _pair_key(child, parent)
    rtl_key = _pair_key(parent2, child2)
    unsure_key = _pair_key(unsure_a, unsure_b)

    def outcome_for(prompt: str):
        if "Globex" in prompt or "Initech" in prompt:
            return DISTINCT, 0.95
        if "Stevens Point" in prompt:
            return SPECIALIZATION_LEFT_TO_RIGHT, 0.9
        if "College of Education" in prompt:
            return SPECIALIZATION_RIGHT_TO_LEFT, 0.9
        if "Node" in prompt or "Vertex" in prompt:
            return INSUFFICIENT_CONTEXT, 0.4
        return SAME_ENTITY, 0.95

    client = _FakeClient(outcome_for)
    _patch_llm(monkeypatch, client)

    entities = [
        same_a, same_b, diff_a, diff_b, child, parent, parent2, child2, unsure_a, unsure_b,
    ]
    result = run_llm_judge_pair_scores(
        object(),
        entities=entities,
        pair_keys={same_key, diff_key, ltr_key, rtl_key, unsure_key},
    )

    assert result is not None
    assert result.scoring_backend == RESOLUTION_ENGINE_LLM_JUDGE
    assert result.outcomes[same_key].outcome == SAME_ENTITY
    assert result.outcomes[diff_key].outcome == DISTINCT
    assert result.outcomes[ltr_key].outcome == SPECIALIZATION_LEFT_TO_RIGHT
    assert result.outcomes[rtl_key].outcome == SPECIALIZATION_RIGHT_TO_LEFT
    assert result.outcomes[unsure_key].outcome == INSUFFICIENT_CONTEXT
    # Confidence and rationale are carried through for audit/review ranking.
    assert result.outcomes[same_key].confidence == 0.95
    assert result.outcomes[same_key].rationale.endswith("x")
    # Five disconnected components get two votes; the insufficient pair is arbitrated.
    assert client.calls == 11


def test_judge_returns_none_without_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    # No usable agent means the run has no adjudicator; the caller's preflight
    # hard-fails on None rather than falling back to a numeric scorer.
    def _raise(_session, *_args):
        raise RuntimeError("no active agent configured")

    monkeypatch.setattr("backend.core.llm.dispatch.get_agent_for_model", _raise)
    monkeypatch.setattr("backend.core.llm.dispatch.get_preferred_codex_agent", _raise)
    a, b = _entity("X"), _entity("Y")

    result = run_llm_judge_pair_scores(
        object(),
        entities=[a, b],
        pair_keys={_pair_key(a, b)},
    )

    assert result is None


def test_packet_call_failure_holds_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = _entity("X"), _entity("Y")
    key = _pair_key(a, b)

    class _BoomCompletions:
        def create(self, **_kw):
            raise RuntimeError("upstream 500")

    client = SimpleNamespace(chat=SimpleNamespace(completions=_BoomCompletions()))
    _patch_llm(monkeypatch, client)

    with pytest.raises(sb.AdjudicatorFailedError, match="component judge failed"):
        run_llm_judge_pair_scores(object(), entities=[a, b], pair_keys={key})

def test_malformed_packet_response_holds_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = _entity("X"), _entity("Y")
    key = _pair_key(a, b)

    class _GarbageCompletions:
        def create(self, **_kw):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="not json at all"))]
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=_GarbageCompletions()))
    _patch_llm(monkeypatch, client)

    with pytest.raises(sb.AdjudicatorFailedError, match="component judge failed"):
        run_llm_judge_pair_scores(object(), entities=[a, b], pair_keys={key})
