"""Adjudicator failures HOLD the run instead of silently degrading.

Two incidents motivated this: a dead M3 endpoint silently degraded a 46K-pair
run to the LLM judge (hours of quota burn), and judge quota exhaustion
converted 96K pairs to insufficient_context review junk. The holds live at the
layer that detects each failure: run_learned_pair_scores raises on endpoint
failure, the judge raises on configured-but-unusable client construction, a
typed 429 holds immediately, and a consecutive-failure streak holds on
untyped outages. One flaky call still routes only its pair to review.
"""

from __future__ import annotations

import unittest.mock as mock
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates import (
    scoring_backends as sb,
)
from backend.modules.ontology.identity_resolution.types import (
    AdjudicatorFailedError,
    ResolutionRunCancelled,
)
from backend.tests.unit.agent.llm_judge_test_helpers import FakeClient, patch_llm

pytestmark = pytest.mark.unit

_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


def _entities(project: Project, n: int = 2) -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Acme Corporation {index}" if n > 2 else "Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for index in range(n)
    ]


def _contract(project: Project) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "test-encoder",
            "embedding_top_k": 10,
            "embedding_max_distance": 0.5,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        auto_apply_confidence=0.95,
        review_mode="llm",
        activation_gate_config=_ACTIVATION_GATE_CONFIG,
    )


def _pair_keys(entities: list[Entity]) -> set[str]:
    return {f"{a.id}:{b.id}" for a, b in zip(entities[::2], entities[1::2])}


def test_configured_m3_endpoint_failure_raises_at_detection() -> None:
    """run_learned_pair_scores raises with the cause attached when the served
    endpoint hard-fails; None is reserved for the not-served state."""

    def _dead_remote(*args, **kwargs):
        raise ConnectionError("endpoint down")

    entities = [
        SimpleNamespace(
            id=uuid4(),
            canonical_name=f"E{i}",
            entity_type="organization",
            aliases=[],
            properties={},
            context_summary="",
        )
        for i in range(2)
    ]
    key = f"{entities[0].id}:{entities[1].id}"
    with mock.patch.object(sb, "_score_pairs_remote", _dead_remote):
        with pytest.raises(
            AdjudicatorFailedError,
            match=r"ConnectionError: endpoint down.*holding the run",
        ):
            sb.run_learned_pair_scores(
                model_path="v148",
                entities=entities,
                pair_keys={key},
                remote_url="http://dead:1",
                render_version=7,
            )


def test_m3_hold_propagates_without_touching_the_judge(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add_all(_entities(project))
    contract = _contract(project)
    db_session.add(contract)
    db_session.commit()

    monkeypatch.setattr(
        resolution_candidates, "learned_scorer_remote_url", lambda: "http://dead:1"
    )

    def _raising_m3(**_kw):
        raise AdjudicatorFailedError(
            "the configured M3 reranker endpoint failed; holding the run"
        )

    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", _raising_m3)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _s: True)

    def _judge_spy(*args, **kwargs):
        raise AssertionError("judge must not run when M3 is configured but dead")

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _judge_spy)

    with pytest.raises(AdjudicatorFailedError, match="holding the run"):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
        )


def test_pinned_m3_without_endpoint_fails_before_candidate_work(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    contract = _contract(project)
    contract.metadata_json = {"learned_scorer_model_path": "m3-v153h"}
    db_session.add(contract)
    db_session.commit()

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    with pytest.raises(
        ir.InvalidResolutionContractError,
        match="pins an M3 model.*refusing to fall back",
    ):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
        )


def test_pinned_m3_scoring_guard_never_calls_judge(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    contract = _contract(project)
    contract.metadata_json = {"learned_scorer_model_path": "m3-v153h"}
    entities = _entities(project)

    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)

    def _judge_spy(*args, **kwargs):
        raise AssertionError("judge must not replace a contract-pinned M3 scorer")

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _judge_spy)

    with pytest.raises(AdjudicatorFailedError, match="refusing to fall back"):
        resolution_candidates._adjudicate_pairs(
            object(),
            contract=contract,
            entities=entities,
            scoreable_keys=_pair_keys(entities),
        )


def test_judge_configured_but_unusable_client_holds(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An agent IS configured but its client cannot be built: hold, do not
    silently route the batch to review."""
    agent = SimpleNamespace(
        api_key="k", base_url="https://api.example.com/v1", model="gpt-x", provider="openai"
    )
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_preferred_codex_agent", lambda _s: agent
    )

    def _dead_ctor(*args, **kwargs):
        raise ValueError("revoked key")

    monkeypatch.setattr("backend.core.llm.client.make_sync_chat_client", _dead_ctor)
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.document_entity_resolver.validate_llm_base_url",
        lambda *_a, **_k: None,
    )

    entities = _entities(project, n=2)
    db_session.add_all(entities)
    db_session.flush()
    with pytest.raises(AdjudicatorFailedError, match="unusable"):
        sb.run_llm_judge_pair_scores(
            db_session, entities=entities, pair_keys=_pair_keys(entities)
        )


def test_judge_no_agent_configured_still_returns_none(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No agent at all is a legitimate state: the caller's preflight handles
    it; the judge steps aside with None, not a hold."""

    def _no_agent(_session):
        raise RuntimeError("no usable agent configuration")

    monkeypatch.setattr("backend.core.llm.dispatch.get_preferred_codex_agent", _no_agent)
    result = sb.run_llm_judge_pair_scores(db_session, entities=[], pair_keys=set())
    assert result is None


def test_judge_typed_rate_limit_holds_immediately(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A typed 429 is the definitive quota signal: no streak required."""
    from openai import RateLimitError

    class _FakeRateLimit(RateLimitError):
        def __init__(self) -> None:  # bypass the SDK's response-object ctor
            Exception.__init__(self, "429 insufficient_quota")

    monkeypatch.setenv("LODGE_LLM_JUDGE_ABORT_AFTER_CONSECUTIVE", "50")
    monkeypatch.setenv("LODGE_LLM_JUDGE_CONCURRENCY", "1")

    def _quota_dead(_prompt):
        raise _FakeRateLimit()

    patch_llm(monkeypatch, FakeClient(_quota_dead))
    entities = _entities(project, n=4)
    db_session.add_all(entities)
    db_session.flush()
    with pytest.raises(AdjudicatorFailedError, match="quota"):
        sb.run_llm_judge_pair_scores(
            db_session, entities=entities, pair_keys=_pair_keys(entities)
        )


def test_component_judge_provider_failure_holds_immediately(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Either missing independent vote holds instead of weakening consensus."""
    monkeypatch.setenv("LODGE_LLM_JUDGE_ABORT_AFTER_CONSECUTIVE", "3")
    monkeypatch.setenv("LODGE_LLM_JUDGE_CONCURRENCY", "1")

    def _always_fail(_prompt):
        raise RuntimeError("connection reset")

    patch_llm(monkeypatch, FakeClient(_always_fail))
    entities = _entities(project, n=8)
    db_session.add_all(entities)
    db_session.flush()
    with pytest.raises(AdjudicatorFailedError, match="component judge failed"):
        sb.run_llm_judge_pair_scores(
            db_session, entities=entities, pair_keys=_pair_keys(entities)
        )


def test_component_judge_preserves_operator_cancellation(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _cancel(_prompt):
        raise ResolutionRunCancelled("operator cancelled")

    patch_llm(monkeypatch, FakeClient(_cancel))
    entities = _entities(project, n=2)
    db_session.add_all(entities)
    db_session.flush()

    with pytest.raises(ResolutionRunCancelled, match="operator cancelled"):
        sb.run_llm_judge_pair_scores(
            db_session, entities=entities, pair_keys=_pair_keys(entities)
        )


def test_single_component_vote_failure_holds_the_packet(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A packet needs both independent votes; one missing vote is not consensus."""
    monkeypatch.setenv("LODGE_LLM_JUDGE_ABORT_AFTER_CONSECUTIVE", "3")
    monkeypatch.setenv("LODGE_LLM_JUDGE_CONCURRENCY", "1")

    calls = {"n": 0}

    def _flaky(_prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient blip")
        return ("distinct", 0.9)

    patch_llm(monkeypatch, FakeClient(_flaky))
    entities = _entities(project, n=4)
    db_session.add_all(entities)
    db_session.flush()
    with pytest.raises(AdjudicatorFailedError, match="component judge failed"):
        sb.run_llm_judge_pair_scores(
            db_session, entities=entities, pair_keys=_pair_keys(entities)
        )
