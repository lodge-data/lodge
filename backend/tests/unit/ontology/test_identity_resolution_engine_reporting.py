"""Engine/backend reporting and outcome-based candidate persistence.

The categorical resolver adjudicates each pair into one of the five
RESOLUTION_OUTCOMES via the served M3 multi-outcome reranker
(``learned_cross_encoder``) or its configured-LLM stand-in (``llm_judge``).
These tests pin which backend a run reports and how each categorical outcome
becomes a candidate action and a decision. There is no numeric score, threshold,
splink, or calibrated fallback any more.
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.core.llm.dispatch as llm_dispatch
import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.durable_decisions as durable_decisions
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionCandidate,
    EntityResolutionContract,
    IdentityNamespace,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    SPECIALIZATION_LEFT_TO_RIGHT,
    PairResolution,
)

_TEST_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


def _patch_m3(
    monkeypatch: pytest.MonkeyPatch,
    *,
    outcome: str,
    confidence: float = 0.97,
    rationale: str = "",
) -> None:
    """Serve M3 and make it return ``outcome`` for every pair.

    Patches the remote-URL probe in both the run orchestrator (so the
    no-adjudicator preflight passes and the run reports ``learned_cross_encoder``)
    and the candidate scorer (so the scoring path POSTs to the served reranker),
    plus the remote call itself, so the test never touches the network.
    """

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: "http://gpu:8009")
    monkeypatch.setattr(
        resolution_candidates, "learned_scorer_remote_url", lambda: "http://gpu:8009"
    )

    def fake_learned(*, model_path, entities, pair_keys, remote_url, render_version, **_kwargs):
        return PairResolutionResult(
            outcomes={key: PairResolution(outcome, confidence, rationale) for key in pair_keys},
            scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        )

    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", fake_learned)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)
    monkeypatch.setattr(
        resolution_candidates,
        "validate_remote_scorer_contract",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        resolution_candidates,
        "remote_scorer_outcome_thresholds",
        lambda _url: {
            SAME_ENTITY: 0.95,
            DISTINCT: 0.95,
            SPECIALIZATION_LEFT_TO_RIGHT: 0.95,
        },
    )


def _patch_llm_judge(
    monkeypatch: pytest.MonkeyPatch,
    *,
    outcome: str,
    confidence: float = 0.97,
    rationale: str = "",
) -> None:
    """M3 is not served; the configured chat LLM judge stands in.

    Leaves the reranker URL unset (so the run reports ``llm_judge``), satisfies the
    preflight by making an agent appear configured, and replaces the judge call
    with a fixed categorical verdict so no real LLM is invoked.
    """

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(llm_dispatch, "get_active_agent", lambda session: object())

    def fake_judge(session, *, entities, pair_keys, **_kwargs):
        return PairResolutionResult(
            outcomes={key: PairResolution(outcome, confidence, rationale) for key in pair_keys},
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", fake_judge)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)


def _acme_entities(project: Project) -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        ),
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        ),
    ]


def _org_contract(
    project: Project,
    *,
    strategy: str = "qa_sample",
    candidate_storage_policy: dict | None = None,
    metadata_json: dict | None = None,
    weak_identifier_namespaces: list[str] | None = None,
    cluster_validation_policy: dict | None = None,
) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy=strategy,
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=weak_identifier_namespaces or [],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy=candidate_storage_policy,
        metadata_json=metadata_json or {},
        cluster_validation_policy=cluster_validation_policy or {},
        qa_sample_size=1,
        activation_gate_config=_TEST_ACTIVATION_GATE_CONFIG,
    )


def _run(db_session: Session, project: Project, contract: EntityResolutionContract, **kwargs):
    db_session.add_all([*_acme_entities(project), contract])
    db_session.commit()
    return ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        **kwargs,
    )


def test_m3_served_run_reports_learned_cross_encoder_engine(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run adjudicated by the served M3 reranker reports
    ``learned_cross_encoder`` everywhere the backend is surfaced -- the run engine,
    the run metadata, the probabilistic stage summary, and each candidate's
    evidence -- not a numeric/calibrated fallback (those no longer exist)."""

    _patch_m3(monkeypatch, outcome=INSUFFICIENT_CONTEXT)
    result = _run(db_session, project, _org_contract(project))

    assert result.run.engine == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert result.run.metadata_json["scoring_backend"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    probabilistic = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic["scoring_backend"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert probabilistic["outcome_counts"] == {INSUFFICIENT_CONTEXT: 1}
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert candidate.evidence["outcome"] == INSUFFICIENT_CONTEXT


def test_llm_judge_run_reports_llm_judge_engine(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With M3 unserved, the configured chat LLM judge stands in and the run
    reports ``llm_judge`` -- the weaker stand-in -- so an audit can tell a
    judge-scored run from a reranker-scored one."""

    _patch_llm_judge(monkeypatch, outcome=INSUFFICIENT_CONTEXT)
    result = _run(db_session, project, _org_contract(project))

    assert result.run.engine == RESOLUTION_ENGINE_LLM_JUDGE
    assert result.run.metadata_json["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE
    probabilistic = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE
    assert len(result.candidates) == 1
    assert result.candidates[0].evidence["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE


def test_component_consensus_policy_can_cross_soft_auto_merge_guard(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_llm_judge(monkeypatch, outcome=SAME_ENTITY)
    db_session.add(
        IdentityNamespace(tenant_id=project.tenant_id, name="email", display_name="Email")
    )
    db_session.flush()
    contract = _org_contract(
        project,
        strategy="probabilistic_auto",
        weak_identifier_namespaces=["email"],
        cluster_validation_policy={
            "component_consensus_auto_apply": True,
            "component_consensus_min_confidence": 0.95,
        },
        candidate_storage_policy={
            "persist_actions": ["auto_merge"],
            "retain_actions": ["auto_merge"],
        },
    )

    result = _run(db_session, project, contract)

    assert result.run.counts["auto_merge"] == 1
    assert result.candidates[0].evidence["component_consensus_auto_apply"] is True


def test_same_entity_auto_merges_under_probabilistic_auto(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``same_entity`` verdict on a probabilistic_auto contract auto-merges the
    pair: the action is ``auto_merge`` and a graph revision is compiled. There is
    no score threshold -- the categorical outcome is the decision. Aggregate-first
    retention may keep only review rows; the transient auto-merge candidate must still
    become a decision and graph revision before candidate compaction."""

    _patch_m3(monkeypatch, outcome=SAME_ENTITY, confidence=0.99)
    contract = _org_contract(
        project,
        strategy="probabilistic_auto",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["review"],
            "retain_actions": ["review"],
        },
    )
    result = _run(db_session, project, contract)

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["review"] == 0
    assert result.run.counts["cannot_link"] == 0
    assert result.run.engine == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    probabilistic = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic["outcome_counts"] == {SAME_ENTITY: 1}
    assert result.graph_revision is not None


def test_same_entity_held_for_review_when_not_probabilistic_auto(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The structural auto-merge guard still gates a ``same_entity`` verdict: under
    a qa_sample contract the verdict is held for human review rather than
    auto-merged, recorded as the ``strategy_not_probabilistic_auto`` block."""

    _patch_m3(monkeypatch, outcome=SAME_ENTITY)
    result = _run(db_session, project, _org_contract(project, strategy="qa_sample"))

    assert result.run.counts["auto_merge"] == 0
    assert result.run.counts["review"] == 1
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["outcome"] == SAME_ENTITY
    assert candidate.evidence["auto_merge_blocked_reasons"] == ["strategy_not_probabilistic_auto"]


def test_distinct_persists_contract_scoped_cannot_link(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``distinct`` verdict records a contract-scoped cannot-link non-match. When the
    storage policy persists cannot-link candidates, the candidate carries the
    ``learned_reject`` source kind and the decision is an unprotected REJECTED."""

    _patch_m3(monkeypatch, outcome=DISTINCT)
    contract = _org_contract(
        project,
        candidate_storage_policy={
            "persist_actions": ["auto_merge", "review", "cannot_link"],
            "retain_actions": ["auto_merge", "review", "cannot_link"],
        },
    )
    result = _run(db_session, project, contract)

    assert result.run.counts["cannot_link"] == 1
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.source_kind == "learned_reject"
    assert candidate.evidence["outcome"] == DISTINCT
    decision = db_session.get(EntityResolutionDecision, candidate.decision_id)
    assert decision is not None
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is False
    assert decision.resolution_disposition == "auto_applied"


def test_distinct_default_is_transient(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``distinct`` verdict is still counted as a cannot-link, but with the
    default storage policy the cannot-link candidate is a transient decision input
    -- it is not retained as a stored candidate row."""

    _patch_m3(monkeypatch, outcome=DISTINCT)
    result = _run(db_session, project, _org_contract(project))

    assert result.run.counts["cannot_link"] == 1
    assert result.run.counts["candidates_generated"] == 1
    assert result.run.counts["decisions_written"] == 1
    probabilistic = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic["stored_candidates"] == 0
    assert probabilistic["streamed_action_counts"] == {RESOLUTION_CANDIDATE_CANNOT_LINK: 1}
    assert probabilistic["streamed_decisions_written"] == 1
    assert result.run.metadata_json["resolution_stage_timings_sec"]["streamed_decision_write"] > 0
    assert result.run.metadata_json["candidate_summary"]["candidate_storage"]["generated"] == 1
    assert result.candidates == []
    stored = db_session.exec(select(func.count()).select_from(EntityResolutionCandidate)).one()
    assert stored == 0
    decision = db_session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.project_id) == project.id
        )
    ).one()
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is False


def test_streamed_distinct_commits_through_durable_session(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_m3(monkeypatch, outcome=DISTINCT)
    commits = 0
    writes: list[object] = []

    class _DurableSession:
        def commit(self) -> None:
            nonlocal commits
            commits += 1

    durable_session = _DurableSession()

    @contextmanager
    def durable_session_factory():
        yield durable_session

    def fake_streamed_write(session, **_kwargs):
        writes.append(session)
        return 1

    monkeypatch.setattr(
        durable_decisions,
        "_write_streamed_candidate_decisions",
        fake_streamed_write,
    )

    result = _run(
        db_session,
        project,
        _org_contract(project),
        durable_session_factory=durable_session_factory,
    )

    assert result.run.counts["cannot_link"] == 1
    assert writes == [durable_session]
    assert commits == 1


def test_distinct_held_for_review_below_the_confidence_threshold(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A distinct verdict under the required confidence is held for human review
    rather than recorded as a protected non-match: the action becomes ``review``
    and the decision is an unprotected PROPOSED.

    A threshold above 1.0 is unreachable, so it parks every distinct verdict --
    the behaviour the retired ``learned_scorer_disable_cannot_link`` boolean used
    to express, now stated as a confidence rather than a switch."""

    _patch_m3(monkeypatch, outcome=DISTINCT)
    contract = _org_contract(
        project,
        candidate_storage_policy={
            "persist_actions": ["auto_merge", "review", "cannot_link"],
            "retain_actions": ["auto_merge", "review", "cannot_link"],
        },
        metadata_json={"learned_scorer_cannot_link_min_confidence": 1.01},
    )
    result = _run(db_session, project, contract)

    assert result.run.counts["cannot_link"] == 0
    assert result.run.counts["review"] == 1
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.source_kind == "learned_sample"
    assert candidate.evidence["outcome"] == DISTINCT
    decision = db_session.get(EntityResolutionDecision, candidate.decision_id)
    assert decision is not None
    assert decision.status == RESOLUTION_DECISION_PROPOSED
    assert decision.protected is False


def test_distinct_can_create_compacted_reject_decision(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An aggregate-first policy can persist a ``distinct`` cannot-link only as a
    decision input: a contract-scoped REJECTED decision is written, then the candidate
    row is compacted away because the policy retains only review candidates."""

    _patch_m3(monkeypatch, outcome=DISTINCT)
    contract = _org_contract(
        project,
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["cannot_link"],
            "retain_actions": ["review"],
        },
    )
    result = _run(db_session, project, contract)

    assert result.run.counts["cannot_link"] == 1
    assert result.run.counts["decisions_written"] == 1
    assert result.run.counts["candidates_generated"] == 1
    assert result.run.counts["candidates_stored"] == 0
    assert result.run.counts["candidates_compacted"] == 1
    probabilistic = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic["streamed_action_counts"] == {}
    assert probabilistic["streamed_decisions_written"] == 0
    assert result.run.metadata_json["candidate_compaction"]["deleted_by_action"] == {
        RESOLUTION_CANDIDATE_CANNOT_LINK: 1
    }
    assert result.run.metadata_json["candidate_compaction"]["deleted_count"] == 1
    assert db_session.exec(select(func.count()).select_from(EntityResolutionCandidate)).one() == 0
    decision = db_session.exec(
        select(EntityResolutionDecision).where(
            col(EntityResolutionDecision.project_id) == project.id
        )
    ).one()
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is False
    assert decision.resolution_disposition == "auto_applied"
    assert decision.source_kind == "learned_reject"


def test_specialization_outcome_persists_relationship_candidate(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A directional specialization verdict produces a ``specialization`` candidate
    (never a merge): the candidate always persists -- the specialization_of
    relationship is applied from the stored candidate -- and carries the directional
    outcome and the ``learned_specialization`` source kind. ``apply_auto_merge`` is
    off here to isolate candidate generation from relationship application."""

    _patch_m3(monkeypatch, outcome=SPECIALIZATION_LEFT_TO_RIGHT)
    result = _run(db_session, project, _org_contract(project), apply_auto_merge=False)

    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
    assert candidate.source_kind == "learned_specialization"
    assert candidate.evidence["outcome"] == SPECIALIZATION_LEFT_TO_RIGHT
    probabilistic = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic["specialization"] == 1
    assert probabilistic["outcome_counts"] == {SPECIALIZATION_LEFT_TO_RIGHT: 1}
