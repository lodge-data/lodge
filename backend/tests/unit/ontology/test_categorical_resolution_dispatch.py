"""Categorical outcome -> disposition dispatch through ``run_contract_resolution``.

Entity resolution adjudicates each candidate pair into one of five categorical
outcomes (no numeric score, no threshold). A fake adjudicator stands in for the
served M3 reranker / configured LLM judge so the full dispatch is exercised:

* ``same_entity``                  -> candidate action ``auto_merge``
* ``distinct``                     -> ``cannot_link``
* ``specialization_left_to_right`` -> ``specialization_of`` from=left  to=right
* ``specialization_right_to_left`` -> ``specialization_of`` from=right to=left
* ``insufficient_context``         -> ``review``

plus the two structural overrides: a hard-identifier conflict is ``cannot_link``
even on a ``same_entity`` verdict, and a probabilistic run with no adjudicator
hard-fails at the contract preflight.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.adjudication as adjudication
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
import backend.modules.ontology.identity_resolution.scoring_models as scoring_models
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionCandidate,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    SPECIALIZATION_LEFT_TO_RIGHT,
    SPECIALIZATION_RIGHT_TO_LEFT,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs import specialization_apply

pytestmark = pytest.mark.unit

_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


def _entities(
    project: Project,
    *,
    name: str = "Acme Corporation",
    properties: list | None = None,
    entity_types: tuple[str, str] = ("organization", "organization"),
):
    """Two same-name organizations so the name-blocking lane yields one pair."""
    props = properties or [{}, {}]
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name=name,
            aliases=[],
            properties=prop,
            mention_count=1,
        )
        for prop, entity_type in zip(props, entity_types, strict=True)
    ]


def _contract(
    project: Project,
    *,
    hard_identifier_namespaces: list[str] | None = None,
    cannot_link_rules: list[dict] | None = None,
    metadata_json: dict | None = None,
    entity_type_name: str = "organization",
) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        version=1,
        enabled=True,
        # probabilistic_auto is the only strategy that auto-merges a same_entity
        # verdict; qa_sample holds every verdict for review. These tests assert the
        # full outcome -> disposition dispatch (auto_merge included), so the run
        # must be probabilistic_auto.
        strategy="probabilistic_auto",
        hard_identifier_namespaces=hard_identifier_namespaces or [],
        cannot_link_rules=cannot_link_rules or [],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config=_ACTIVATION_GATE_CONFIG,
        metadata_json=metadata_json or {},
    )


def _patch_adjudicator(monkeypatch: pytest.MonkeyPatch, *, outcome: str, confidence: float = 0.95):
    """Stand in for the served M3 reranker / LLM judge with a fixed verdict.

    The fake returns ``outcome`` for every scoreable pair, and the run's
    no-adjudicator preflight is satisfied so the probabilistic contract scores.
    """

    def _fake_judge(_session, *, entities, pair_keys, **_kwargs):
        return PairResolutionResult(
            outcomes={key: PairResolution(outcome, confidence, "fake") for key in pair_keys},
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _fake_judge)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)


def _patch_m3(monkeypatch: pytest.MonkeyPatch, *, outcome: str) -> None:
    def _fake_m3(**kwargs):
        return PairResolutionResult(
            outcomes={key: PairResolution(outcome, 0.51, "fake M3") for key in kwargs["pair_keys"]},
            scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        )

    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: "http://m3")
    monkeypatch.setattr(resolution_candidates, "learned_scorer_model_path", lambda _contract: "m3")
    monkeypatch.setattr(resolution_candidates, "learned_scorer_render_version", lambda _contract: 1)
    monkeypatch.setattr(resolution_candidates, "validate_remote_scorer_contract", lambda *_args: {})
    monkeypatch.setattr(
        resolution_candidates,
        "remote_scorer_outcome_thresholds",
        lambda *_args: {},
    )
    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", _fake_m3)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)


def _run(session: Session, project: Project, contract: EntityResolutionContract):
    return ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )


def _only_candidate(result) -> EntityResolutionCandidate:
    candidates = list(result.candidates)
    assert len(candidates) == 1, [candidate.action for candidate in candidates]
    return candidates[0]


def test_same_entity_dispatches_to_auto_merge(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=SAME_ENTITY)
    contract = _contract(project)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["cannot_link"] == 0
    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_AUTO_MERGE
    assert candidate.evidence["outcome"] == SAME_ENTITY


def test_distinct_dispatches_to_cannot_link(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=DISTINCT)
    contract = _contract(project)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.counts["cannot_link"] == 1
    assert result.run.counts["auto_merge"] == 0
    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.evidence["outcome"] == DISTINCT


def test_insufficient_context_dispatches_to_review(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=INSUFFICIENT_CONTEXT, confidence=0.4)
    contract = _contract(project)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.counts["review"] == 1
    assert result.run.counts["auto_merge"] == 0
    assert result.run.counts["cannot_link"] == 0
    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["outcome"] == INSUFFICIENT_CONTEXT


def test_specialization_left_to_right_records_directional_relationship(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=SPECIALIZATION_LEFT_TO_RIGHT, confidence=0.9)
    captured = _capture_specialization_rows(monkeypatch)
    contract = _contract(project)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
    assert candidate.evidence["outcome"] == SPECIALIZATION_LEFT_TO_RIGHT
    assert len(captured["rows"]) == 1
    row = captured["rows"][0]
    # left_to_right: the child (narrower) is the left/source record; the
    # relationship points from the child (source) to the parent (candidate).
    assert row["from_entity_id"] == str(candidate.source_entity_id)
    assert row["to_entity_id"] == str(candidate.candidate_entity_id)
    assert row["relationship_type"] == "specialization_of"


def test_specialization_right_to_left_records_directional_relationship(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=SPECIALIZATION_RIGHT_TO_LEFT, confidence=0.9)
    captured = _capture_specialization_rows(monkeypatch)
    contract = _contract(project)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
    assert candidate.evidence["outcome"] == SPECIALIZATION_RIGHT_TO_LEFT
    assert len(captured["rows"]) == 1
    row = captured["rows"][0]
    # right_to_left mirrors the direction: the child is the right/candidate record.
    assert row["from_entity_id"] == str(candidate.candidate_entity_id)
    assert row["to_entity_id"] == str(candidate.source_entity_id)
    assert row["relationship_type"] == "specialization_of"


def test_hard_identifier_conflict_overrides_same_entity_verdict(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The adjudicator votes same_entity, but the pair carries conflicting hard
    # identifiers: structural distinctness wins, so the pair is cannot_link.
    # wikidata_qid is a valid organization identifier namespace, so the run's
    # claim backfill materializes the conflicting claims the guard reads.
    _patch_adjudicator(monkeypatch, outcome=SAME_ENTITY)
    contract = _contract(project, hard_identifier_namespaces=["wikidata_qid"])
    db_session.add_all(
        [
            *_entities(
                project,
                properties=[{"wikidata_qid": "Q111"}, {"wikidata_qid": "Q222"}],
            ),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.counts["cannot_link"] == 1
    assert result.run.counts["auto_merge"] == 0
    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.evidence["outcome"] == DISTINCT
    assert candidate.evidence["conflicts"]


def test_auto_apply_all_m3_policy_preserves_configured_cannot_link_rules(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_m3(monkeypatch, outcome=SAME_ENTITY)
    contract = _contract(
        project,
        hard_identifier_namespaces=["wikidata_qid"],
        cannot_link_rules=[
            {"kind": "conflicting_property", "path": "city", "normalization": "location_name"}
        ],
        metadata_json={"application_policy": "auto_apply_all_schema_valid_m3_decisions"},
    )
    db_session.add_all(
        [
            *_entities(
                project,
                properties=[
                    {"wikidata_qid": "Q111", "city": "Greenville"},
                    {"wikidata_qid": "Q222", "city": "Wausau"},
                ],
            ),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.evidence["outcome"] == DISTINCT
    assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert candidate.evidence["conflicts"]
    assert candidate.evidence["property_conflicts"] == ["city"]
    assert candidate.evidence["auto_merge_blocked_reasons"] == []


def test_auto_apply_all_m3_policy_preserves_hard_identifier_conflicts(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_m3(monkeypatch, outcome=SAME_ENTITY)
    contract = _contract(
        project,
        hard_identifier_namespaces=["wikidata_qid"],
        metadata_json={"application_policy": "auto_apply_all_schema_valid_m3_decisions"},
    )
    db_session.add_all(
        [
            *_entities(
                project,
                properties=[{"wikidata_qid": "Q111"}, {"wikidata_qid": "Q222"}],
            ),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.evidence["outcome"] == DISTINCT
    assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert candidate.evidence["conflicts"]


def test_auto_apply_all_m3_policy_merges_cross_root_world_types(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_m3(monkeypatch, outcome=SAME_ENTITY)
    contract = _contract(
        project,
        entity_type_name="*",
        metadata_json={"application_policy": "auto_apply_all_schema_valid_m3_decisions"},
    )
    db_session.add_all(
        [
            *_entities(
                project,
                entity_types=("food_facility", "enforcement_action"),
            ),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_AUTO_MERGE
    assert candidate.evidence["outcome"] == SAME_ENTITY
    assert candidate.evidence["auto_merge_blocked_reasons"] == []


def test_auto_apply_all_m3_policy_preserves_person_identity_boundary(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_m3(monkeypatch, outcome=SAME_ENTITY)
    contract = _contract(
        project,
        entity_type_name="*",
        metadata_json={"application_policy": "auto_apply_all_schema_valid_m3_decisions"},
    )
    db_session.add_all(
        [
            *_entities(
                project,
                name="Saint Joseph",
                entity_types=("person", "organization"),
            ),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["auto_merge_blocked_reasons"] == [
        "incompatible_identity_type_boundary"
    ]


def test_hard_identifier_conflict_allows_specialization_verdict(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=SPECIALIZATION_LEFT_TO_RIGHT)
    captured = _capture_specialization_rows(monkeypatch)
    contract = _contract(project, hard_identifier_namespaces=["wikidata_qid"])
    db_session.add_all(
        [
            *_entities(
                project,
                properties=[{"wikidata_qid": "Q111"}, {"wikidata_qid": "Q222"}],
            ),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
    assert candidate.evidence["outcome"] == SPECIALIZATION_LEFT_TO_RIGHT
    assert candidate.evidence["conflicts"]
    assert len(captured["rows"]) == 1


def test_property_conflict_allows_specialization_verdict(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_adjudicator(monkeypatch, outcome=SPECIALIZATION_RIGHT_TO_LEFT)
    captured = _capture_specialization_rows(monkeypatch)
    contract = _contract(
        project,
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": "city",
                "normalization": "location_name",
            }
        ],
    )
    db_session.add_all(
        [
            *_entities(project, properties=[{"city": "Greenville"}, {"city": "Wausau"}]),
            contract,
        ]
    )
    db_session.commit()

    result = _run(db_session, project, contract)

    candidate = _only_candidate(result)
    assert candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
    assert candidate.evidence["outcome"] == SPECIALIZATION_RIGHT_TO_LEFT
    assert candidate.evidence["property_conflicts"] == ["city"]
    assert len(captured["rows"]) == 1


def test_probabilistic_run_without_adjudicator_falls_back_to_review(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No served M3 (no remote URL) and no configured chat agent. Refusing made the
    # contract unrunnable, so the run proceeds and people decide every pair.
    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr("backend.core.llm.dispatch.get_active_agent", lambda _session: None)
    contract = _contract(project)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.engine == RESOLUTION_ENGINE_HUMAN_REVIEW
    assert result.run.counts["auto_merge"] == 0
    assert result.run.counts["cannot_link"] == 0
    assert result.run.counts["review"] >= 1


def _capture_specialization_rows(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Capture the specialization relationship plan rows the run applies.

    The full plan import (graph-fact proposal + accept) is covered by the
    multi-outcome import tests; here we only assert the directional rows the
    dispatch produced, so the real importer is replaced with a capturing stub.
    """

    captured: dict = {"rows": []}

    def _fake_import(_session, *, rows, **_kwargs):
        captured["rows"] = list(rows)
        return SimpleNamespace(errors=[], stats={"created": len(rows)})

    monkeypatch.setattr(
        specialization_apply, "import_specialization_relationship_plan_rows", _fake_import
    )
    return captured


# --- M3 auto-apply confidence gate + LLM-judge escalation cascade ---------------


def _install_cascade(
    monkeypatch,
    *,
    m3,
    judge,
    threshold,
    review_mode="llm",
    threshold_policy="contract",
    application_policy=None,
):
    """Wire _adjudicate_pairs' dependencies: M3 served iff ``m3`` is not None, the
    judge returns ``judge`` (or None). ``review_mode`` governs where M3's below-gate
    uncertain tail goes (``llm`` escalates, ``manual`` holds for a human). Returns a
    closure over the pair keys."""

    monkeypatch.setattr(
        resolution_candidates,
        "learned_scorer_remote_url",
        lambda: "http://m3" if m3 is not None else None,
    )
    monkeypatch.setattr(
        resolution_candidates,
        "learned_scorer_model_path",
        lambda contract: "m" if m3 is not None else None,
    )
    monkeypatch.setattr(resolution_candidates, "learned_scorer_render_version", lambda contract: 1)
    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", lambda **kw: m3)
    monkeypatch.setattr(resolution_candidates, "validate_remote_scorer_contract", lambda *_: {})
    monkeypatch.setattr(resolution_candidates, "remote_scorer_outcome_thresholds", lambda *_: {})
    monkeypatch.setattr(
        resolution_candidates, "run_llm_judge_pair_scores", lambda session, **kw: judge
    )
    monkeypatch.setattr(scoring_models, "resolution_scorer_url", lambda *_a, **_k: None)
    monkeypatch.setattr(adjudication, "non_discriminative_entity_ids", lambda *_a, **_k: set())
    contract = SimpleNamespace(
        auto_apply_confidence=threshold,
        review_mode=review_mode,
        project_id=uuid4(),
        tenant_id=uuid4(),
        entity_type_name="person",
        metadata_json={
            "learned_scorer_threshold_policy": threshold_policy,
            **({"application_policy": application_policy} if application_policy else {}),
        },
    )
    return lambda keys: resolution_candidates._adjudicate_pairs(
        None, contract=contract, entities=[], scoreable_keys=set(keys)
    )


def test_confident_m3_applies_and_uncertain_escalates_to_the_judge(monkeypatch):
    m3 = PairResolutionResult(
        outcomes={
            "a:b": PairResolution(SAME_ENTITY, 0.95),  # confident -> M3 keeps it
            "c:d": PairResolution(DISTINCT, 0.40),  # below threshold -> escalate
            "e:f": PairResolution(INSUFFICIENT_CONTEXT, 0.0),  # M3 unsure -> escalate
        },
        scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    )
    judge = PairResolutionResult(
        outcomes={"c:d": PairResolution(SAME_ENTITY, 0.9), "e:f": PairResolution(DISTINCT, 0.8)},
        scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
    )
    outcomes, backends, _error = _install_cascade(monkeypatch, m3=m3, judge=judge, threshold=0.7)(
        ["a:b", "c:d", "e:f"]
    )
    assert outcomes["a:b"] == PairResolution(SAME_ENTITY, 0.95)
    assert backends["a:b"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert outcomes["c:d"] == PairResolution(SAME_ENTITY, 0.9)
    assert backends["c:d"] == RESOLUTION_ENGINE_LLM_JUDGE
    assert outcomes["e:f"] == PairResolution(DISTINCT, 0.8)
    assert backends["e:f"] == RESOLUTION_ENGINE_LLM_JUDGE


def test_uncertain_m3_without_a_judge_routes_to_review(monkeypatch):
    m3 = PairResolutionResult(
        outcomes={
            "a:b": PairResolution(SAME_ENTITY, 0.95),
            "c:d": PairResolution(DISTINCT, 0.40),
        },
        scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    )
    outcomes, backends, _error = _install_cascade(monkeypatch, m3=m3, judge=None, threshold=0.7)(
        ["a:b", "c:d"]
    )
    assert outcomes["a:b"] == PairResolution(SAME_ENTITY, 0.95)  # confident M3 still applies
    # llm mode but no judge configured -> M3's tentative verdict stands unrelabeled
    # and the contract thresholds decide it. Forcing review here put every pair in
    # front of a human, including ones already above the auto-accept threshold.
    assert outcomes["c:d"] == PairResolution(DISTINCT, 0.40)
    assert backends["c:d"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER


def test_zero_threshold_applies_every_m3_outcome_without_escalating(monkeypatch):
    m3 = PairResolutionResult(
        outcomes={"a:b": PairResolution(DISTINCT, 0.10)},
        scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    )
    adjudicate = _install_cascade(monkeypatch, m3=m3, judge=None, threshold=0.0)

    def _no_escalation(session, **kw):
        raise AssertionError("threshold 0.0 must not escalate a decisive M3 outcome")

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _no_escalation)
    outcomes, backends, _error = adjudicate(["a:b"])
    assert outcomes["a:b"] == PairResolution(DISTINCT, 0.10)
    assert backends["a:b"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER


def test_auto_apply_all_policy_bypasses_model_thresholds_for_decisive_m3_outcomes(
    monkeypatch,
):
    m3 = PairResolutionResult(
        outcomes={
            "a:b": PairResolution(SAME_ENTITY, 0.10),
            "c:d": PairResolution(INSUFFICIENT_CONTEXT, 0.0),
        },
        scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    )
    adjudicate = _install_cascade(
        monkeypatch,
        m3=m3,
        judge=None,
        threshold=0.95,
        review_mode="manual",
        threshold_policy="model",
        application_policy="auto_apply_all_schema_valid_m3_decisions",
    )
    monkeypatch.setattr(
        resolution_candidates,
        "remote_scorer_outcome_thresholds",
        lambda *_: {SAME_ENTITY: 0.999},
    )

    outcomes, backends, _error = adjudicate(["a:b", "c:d"])

    assert outcomes["a:b"] == PairResolution(SAME_ENTITY, 0.10)
    assert backends["a:b"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
    assert outcomes["c:d"] == PairResolution(INSUFFICIENT_CONTEXT, 0.0)


def test_no_m3_and_no_judge_routes_every_pair_to_review(monkeypatch):
    outcomes, backends, error = _install_cascade(monkeypatch, m3=None, judge=None, threshold=0.0)(
        ["a:b"]
    )

    assert error is None
    assert outcomes["a:b"].outcome == INSUFFICIENT_CONTEXT
    assert backends == {"a:b": RESOLUTION_ENGINE_HUMAN_REVIEW}


def test_manual_review_mode_holds_uncertain_m3_for_a_human_not_the_judge(monkeypatch):
    # review_mode="manual": M3's below-gate tail is NOT escalated to the judge. The
    # tentative outcome is preserved and the contract thresholds decide it, which
    # still routes a 0.40 distinct to review -- on its confidence, not on a flag.
    m3 = PairResolutionResult(
        outcomes={
            "a:b": PairResolution(SAME_ENTITY, 0.95),  # confident -> M3 applies
            "c:d": PairResolution(DISTINCT, 0.40),  # below gate -> human review
        },
        scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    )
    adjudicate = _install_cascade(
        monkeypatch, m3=m3, judge=None, threshold=0.7, review_mode="manual"
    )

    def _no_escalation(session, **kw):
        raise AssertionError("review_mode=manual must not escalate to the LLM judge")

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _no_escalation)
    outcomes, backends, _error = adjudicate(["a:b", "c:d"])
    assert outcomes["a:b"] == PairResolution(SAME_ENTITY, 0.95)
    assert outcomes["c:d"] == PairResolution(DISTINCT, 0.40)
    assert backends["c:d"] == RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER
