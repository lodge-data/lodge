"""Per-outcome auto-apply gates: each model carries its own calibrated
thresholds; a global gate makes strong classes pay for the weakest one's noise."""

from __future__ import annotations

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    PairResolutionResult,
    remote_scorer_outcome_thresholds,
    validate_remote_scorer_contract,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    SPECIALIZATION_RIGHT_TO_LEFT,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError

pytestmark = pytest.mark.unit

_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


def _entities(project: Project, *, entity_type: str = "organization") -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name="Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]


def _contract(
    project: Project,
    *,
    entity_type_name: str = "organization",
    metadata_json: dict | None = None,
) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        # allow_sql_only_blocking is the fixture opt-out the orchestrator
        # documents; without it every test here dies on the semantic-lane
        # backstop before reaching the behaviour under test.
        splink_blocking_config={
            "max_block_size": 10,
            "max_candidate_pairs": 100,
            "allow_sql_only_blocking": True,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        # Global gate deliberately ABOVE the model's spec_RL threshold: only
        # the per-outcome gate can auto-apply the outcome below.
        auto_apply_confidence=0.95,
        review_mode="manual",
        activation_gate_config=_ACTIVATION_GATE_CONFIG,
        metadata_json=metadata_json or {},
    )


def _patch_m3(
    monkeypatch: pytest.MonkeyPatch,
    *,
    outcome: str,
    confidence: float,
    thresholds: dict[str, float] | None,
) -> None:
    def _fake_m3(**kwargs):
        pair_keys = kwargs["pair_keys"]
        return PairResolutionResult(
            outcomes={key: PairResolution(outcome, confidence, "m3") for key in pair_keys},
            scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        )

    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", _fake_m3)
    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: "http://fake:1")
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _s: True)
    monkeypatch.setattr(
        resolution_candidates,
        "remote_scorer_outcome_thresholds",
        lambda _url: thresholds,
    )
    if thresholds is None:

        def _missing_thresholds(*_args, **_kwargs):
            raise AdjudicatorFailedError("missing calibrated outcome thresholds")

        monkeypatch.setattr(
            resolution_candidates,
            "validate_remote_scorer_contract",
            _missing_thresholds,
        )
    else:
        monkeypatch.setattr(
            resolution_candidates,
            "validate_remote_scorer_contract",
            lambda *_args, **_kwargs: {},
        )


def test_per_outcome_threshold_admits_below_global_gate(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """spec_RL at 0.90 confidence: global gate 0.95 would escalate it, but the
    model's calibrated spec_RL threshold (0.83) auto-applies it."""
    db_session.add_all(_entities(project))
    contract = _contract(project)
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome=SPECIALIZATION_RIGHT_TO_LEFT,
        confidence=0.90,
        thresholds={SPECIALIZATION_RIGHT_TO_LEFT: 0.83},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    candidates = list(result.candidates)
    assert len(candidates) == 1
    assert candidates[0].action == RESOLUTION_CANDIDATE_SPECIALIZATION


def test_per_outcome_threshold_blocks_above_global_gate(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """same_entity at 0.96: the global 0.95 would auto-merge, but the model's
    calibrated same_entity threshold (0.97) routes it to review instead."""
    db_session.add_all(_entities(project))
    contract = _contract(project)
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome="same_entity",
        confidence=0.96,
        thresholds={"same_entity": 0.97},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    candidates = list(result.candidates)
    assert len(candidates) == 1
    assert candidates[0].action != RESOLUTION_CANDIDATE_AUTO_MERGE


def test_contract_threshold_policy_can_override_model_gates(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add_all(_entities(project))
    contract = _contract(
        project,
        metadata_json={"learned_scorer_threshold_policy": "contract"},
    )
    contract.auto_apply_confidence = 0.0
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome=SPECIALIZATION_RIGHT_TO_LEFT,
        confidence=0.10,
        thresholds={SPECIALIZATION_RIGHT_TO_LEFT: 0.99},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert list(result.candidates)[0].action == RESOLUTION_CANDIDATE_SPECIALIZATION


def test_unknown_threshold_policy_fails_closed(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add_all(_entities(project))
    contract = _contract(
        project,
        metadata_json={"learned_scorer_threshold_policy": "surprise"},
    )
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome=SPECIALIZATION_RIGHT_TO_LEFT,
        confidence=0.99,
        thresholds={SPECIALIZATION_RIGHT_TO_LEFT: 0.5},
    )
    with pytest.raises(AdjudicatorFailedError, match="threshold_policy"):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
        )


def test_wildcard_contract_applies_person_guard_to_actual_endpoints(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add_all(_entities(project, entity_type="person"))
    contract = _contract(project, entity_type_name="*")
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome="same_entity",
        confidence=0.99,
        thresholds={"same_entity": 0.97},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=False,
    )
    candidates = list(result.candidates)
    assert len(candidates) == 1
    assert candidates[0].action != RESOLUTION_CANDIDATE_AUTO_MERGE
    assert candidates[0].evidence["auto_merge_blocked_reasons"] == [
        "person_probabilistic_auto_merge_disabled"
    ]


def test_missing_thresholds_hold_instead_of_falling_back_to_global(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session.add_all(_entities(project))
    contract = _contract(project)
    db_session.add(contract)
    db_session.commit()

    _patch_m3(monkeypatch, outcome="same_entity", confidence=0.96, thresholds=None)
    with pytest.raises(AdjudicatorFailedError, match="calibrated outcome thresholds"):
        ir.run_contract_resolution(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
        )


def test_threshold_fetch_sanitizes_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Response:
        def raise_for_status(self) -> None: ...
        def json(self) -> dict:
            return {
                "outcome_auto_thresholds": {
                    "same_entity": "0.93",
                    "distinct": 1.7,  # out of range -> dropped
                    "not_an_outcome": 0.5,  # unknown -> dropped
                    "specialization_right_to_left": None,  # unparseable -> dropped
                }
            }

    import httpx

    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: _Response())
    thresholds = remote_scorer_outcome_thresholds("http://fake:1")
    assert thresholds == {"same_entity": 0.93}


def test_remote_scorer_metadata_refreshes_runtime_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads = iter(
        [
            {"model_config": {"effective_sha256": "before"}},
            {"model_config": {"effective_sha256": "after"}},
        ]
    )

    class _Response:
        def __init__(self, payload: dict) -> None:
            self.payload = payload

        def raise_for_status(self) -> None: ...

        def json(self) -> dict:
            return self.payload

    import httpx

    from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
        remote_scorer_metadata,
    )

    monkeypatch.setattr(httpx, "get", lambda _url, **_kwargs: _Response(next(payloads)))

    assert remote_scorer_metadata("http://fake:1")["model_config"]["effective_sha256"] == ("before")
    assert remote_scorer_metadata("http://fake:1")["model_config"]["effective_sha256"] == ("after")


def test_remote_scorer_contract_rejects_model_or_render_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from backend.modules.ontology.identity_resolution.candidates import scorer_config

    contract = SimpleNamespace(
        metadata_json={
            "learned_scorer_model_path": "/models/v148/output",
            "learned_scorer_render_version": 7,
        }
    )
    monkeypatch.setattr(
        scorer_config,
        "remote_scorer_metadata",
        lambda _url: {
            "model_id": "wrong-model",
            "render_version": 6,
            "outcome_auto_thresholds": {"same_entity": 0.99},
        },
    )

    with pytest.raises(AdjudicatorFailedError, match="model mismatch"):
        validate_remote_scorer_contract("http://fake:1", contract)


def test_auto_merge_floor_routes_a_low_confidence_same_entity_to_review(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive bridge-edge shape: same_entity at 0.335, well under the floor.

    "C/FE" against its own China branch scored 0.335 and merged anyway, because
    nothing on the same-entity path consulted confidence. It becomes review.
    """
    db_session.add_all(_entities(project))
    contract = _contract(
        project,
        metadata_json={"learned_scorer_auto_merge_min_confidence": 0.9},
    )
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome="same_entity",
        confidence=0.335,
        thresholds={"same_entity": 0.30},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    candidates = list(result.candidates)
    assert len(candidates) == 1
    assert candidates[0].action == RESOLUTION_CANDIDATE_REVIEW


def test_auto_merge_floor_still_admits_a_confident_same_entity(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The floor must not cost the merges the scorer gets right (FBI == FBI)."""
    db_session.add_all(_entities(project))
    contract = _contract(
        project,
        metadata_json={"learned_scorer_auto_merge_min_confidence": 0.9},
    )
    db_session.add(contract)
    db_session.commit()

    _patch_m3(
        monkeypatch,
        outcome="same_entity",
        confidence=1.0,
        thresholds={"same_entity": 0.30},
    )
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    candidates = list(result.candidates)
    assert len(candidates) == 1
    assert candidates[0].action == RESOLUTION_CANDIDATE_AUTO_MERGE
