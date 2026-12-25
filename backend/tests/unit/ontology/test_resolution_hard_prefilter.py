"""Impossible binary pairs must never reach statistical/model adjudication."""

from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.e2e_path_audit.resolution.findings import _add_latest_run_findings
from backend.modules.ontology.e2e_scale.gates.resolution import resolution_audit_quality_failures
from backend.modules.ontology.identity_resolution.candidates import classification
from backend.modules.ontology.identity_resolution.candidates.claim_conflicts import _ClaimValue
from backend.modules.ontology.identity_resolution.candidates.classification import (
    CandidateBatchState,
    score_and_classify_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.partition_checkpoints import (
    capture_partition_state,
    load_candidate_partition,
    save_candidate_partition,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    INSUFFICIENT_CONTEXT,
    SPECIALIZATION_LEFT_TO_RIGHT,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.run_completion import (
    effective_resolution_engine,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope


def _batch(db_session, project, monkeypatch, *, binary=True, hard_conflict=False):
    contract = EntityResolutionContract(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name="organization",
        strategy="probabilistic_auto",
        hard_identifier_namespaces=["wikidata_qid"] if hard_conflict else [],
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": "gender",
                "required": True,
                "value_aliases": {"men": "male", "women": "female"},
            }
        ],
        metadata_json={
            "binary_fs_scorer": {
                "enabled": True,
                "acknowledged_binary_entity_type": True,
                "comparisons": [{"field": "canonical_name"}],
            }
        }
        if binary
        else {},
        candidate_storage_policy={"retain_decision_candidates": True},
    )
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="organization",
            canonical_name=f"Team {i}",
            properties=props,
        )
        for i, props in enumerate([{"gender": "men"}, {"gender": "women"}, {"gender": "MALE"}, {}])
    ]
    db_session.add_all([contract, *entities])
    db_session.flush()
    run = EntityResolutionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="organization",
    )
    db_session.add(run)
    db_session.flush()
    keys = [":".join(sorted([str(entities[0].id), str(entity.id)])) for entity in entities[1:]]
    if hard_conflict:
        monkeypatch.setattr(
            classification,
            "_claims_by_entity",
            lambda *_a, **_k: {
                entities[0].id: [_ClaimValue("wikidata_qid", "Q1", None)],
                entities[2].id: [_ClaimValue("wikidata_qid", "Q2", None)],
            },
        )
    return contract, run, entities, keys


def _classify(db_session, contract, run, keys, adjudicate, *, progress=None):
    state = CandidateBatchState(registered_world_types=frozenset({"organization"}))
    actions = {}
    score_and_classify_pairs(
        db_session,
        contract=contract,
        run=run,
        batch_pair_keys=keys,
        pair_actions=actions,
        batch_truncated=False,
        state=state,
        scope=TypeCandidateScope(False, ("organization",), (), False),
        adjudicate_pairs=adjudicate,
        progress=progress,
    )
    return state, actions


def test_mixed_binary_batch_filters_conflicts_before_every_scorer(db_session, project, monkeypatch):
    contract, run, entities, keys = _batch(db_session, project, monkeypatch)
    calls, totals = [], []

    def scorer(_session, **kwargs):
        calls.append(kwargs)
        return (
            {k: PairResolution(INSUFFICIENT_CONTEXT, 0.0) for k in kwargs["scoreable_keys"]},
            dict.fromkeys(kwargs["scoreable_keys"], "llm_judge"),
            None,
        )

    state, actions = _classify(
        db_session,
        contract,
        run,
        keys,
        scorer,
        progress=SimpleNamespace(scoring_total_add=totals.append),
    )
    assert len(calls) == 1
    assert calls[0]["scoreable_keys"] == set(keys[1:])
    assert entities[1].id not in {e.id for e in calls[0]["entities"]}
    assert totals == [2]
    assert actions[keys[0]] == "cannot_link"
    assert (
        actions[keys[1]] == actions[keys[2]] == "review"
    )  # Aliases agree; missing is not distinct.
    assert state.prefiltered_conflict_pairs == 1
    assert state.scoreable_pairs == 2
    assert state.scoring_backend == "llm_judge"
    candidate = next(c for c in state.candidates if c.pair_key == keys[0])
    assert candidate.evidence["property_conflicts"] == ["gender"]
    assert candidate.evidence["rejected_before_scoring"] is True
    assert candidate.evidence["scoring_backend"] == "sql_deterministic"
    assert db_session.exec(
        select(EntityResolutionCandidate).where(EntityResolutionCandidate.run_id == run.id)
    ).all()


def test_all_impossible_pairs_skip_adjudicator_and_retain_evidence(
    db_session, project, monkeypatch
):
    contract, run, _, keys = _batch(db_session, project, monkeypatch, hard_conflict=True)
    state, actions = _classify(
        db_session,
        contract,
        run,
        keys[:2],
        lambda *_a, **_k: pytest.fail("Impossible pairs reached the scorer"),
    )
    assert set(actions.values()) == {"cannot_link"}
    assert state.prefiltered_conflict_pairs == 2
    assert state.scoreable_pairs == 0
    assert state.scoring_backend == "sql_deterministic"
    assert all(c.evidence["rejected_before_scoring"] for c in state.candidates)
    assert any(c.evidence["conflicts"] for c in state.candidates)

    # A resumed partition must retain its audit and must not count structural
    # rejections as model work that needs to be repeated.
    payloads = {}
    checkpoint = SimpleNamespace(
        save=lambda *, kind, input_digest, payload, **_k: payloads.update(
            {(kind, input_digest): payload}
        ),
        load=lambda *, kind, input_digest: payloads.get((kind, input_digest)),
    )
    common = dict(
        checkpoint_store=checkpoint,
        input_digest="binary-hard-conflicts",
        run=run,
        lane="embedding_ann",
        shard_index=0,
        shard_count=1,
    )
    save_candidate_partition(
        db_session,
        **common,
        state=state,
        before=capture_partition_state(CandidateBatchState()),
        fresh_pair_keys=keys[:2],
        pair_actions=actions,
        lane_stats={"candidate_pairs": 2},
        progress=None,
    )
    resumed_run = EntityResolutionRun(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
    )
    db_session.add(resumed_run)
    db_session.flush()
    common["run"] = resumed_run
    restored, restored_actions, progress = CandidateBatchState(), {}, []
    result = load_candidate_partition(
        db_session,
        **common,
        contract=contract,
        state=restored,
        pair_actions=restored_actions,
        seen_digests=set(),
        progress=SimpleNamespace(partition_restored=lambda **data: progress.append(data)),
    )
    assert result.fresh_pair_count == 2
    assert restored_actions == actions
    assert restored.prefiltered_conflict_pairs == 2
    assert restored.scoreable_pairs == 0
    assert restored.scoring_backend == "sql_deterministic"
    assert progress == [{"scoreable_pairs": 0}]
    assert all(c.evidence["rejected_before_scoring"] for c in restored.candidates)


def test_nonbinary_conflicts_still_allow_related_facets(db_session, project, monkeypatch):
    contract, run, _, keys = _batch(db_session, project, monkeypatch, binary=False)
    seen = []

    def scorer(_session, **kwargs):
        seen.extend(kwargs["scoreable_keys"])
        return (
            {keys[0]: PairResolution(SPECIALIZATION_LEFT_TO_RIGHT, 1.0)},
            {keys[0]: "llm_judge"},
            None,
        )

    state, actions = _classify(db_session, contract, run, keys[:1], scorer)
    assert seen == keys[:1]
    assert state.prefiltered_conflict_pairs == 0
    assert actions[keys[0]] == "specialization"


@pytest.mark.parametrize(
    "overrides,accepted",
    [
        ({}, True),
        ({"candidate_pairs_rejected_before_scoring": 1}, False),
        ({"candidate_pairs_adjudication_requested": 1}, False),
        ({"cannot_link": 1}, False),
        ({"auto_merge": 1}, False),
        ({"review_total": 1}, False),
        ({"specialization": 1}, False),
        ({"candidate_pairs": 0}, False),
    ],
)
def test_audits_require_proof_every_pair_was_rejected_without_scoring(overrides, accepted):
    summary = {
        "candidate_pairs": 2,
        "candidate_pairs_rejected_before_scoring": 2,
        "candidate_pairs_adjudication_requested": 0,
        "cannot_link": 2,
        "scoring_backend": "sql_deterministic",
        **overrides,
    }
    row = {
        "entity_type_name": "organization",
        "status": "completed",
        "engine": "sql_deterministic",
        "contract_strategy": "probabilistic_auto",
        "counts": {"candidate_pairs_considered": 2},
        "metadata_json": {
            "activation_gate": {"status": "pass", "blocked": False},
            "candidate_summary": {"probabilistic": summary},
        },
    }
    findings = []
    _add_latest_run_findings(findings, row)
    warned = any(f["code"] == "resolution_probabilistic_scoring_fallback" for f in findings)
    assert warned is not accepted
    failures = resolution_audit_quality_failures({"resolution": {"latest_runs_by_type": [row]}})
    assert bool(failures) is not accepted
    assert effective_resolution_engine("unavailable", {"probabilistic": summary}) == (
        "sql_deterministic" if accepted else "unavailable"
    )

    # Skipping an unnecessary scorer never bypasses activation or completeness.
    summary["candidate_pairs_truncated"] = True
    row["metadata_json"]["activation_gate"] = {"status": "fail", "blocked": True}
    failures = resolution_audit_quality_failures({"resolution": {"latest_runs_by_type": [row]}})
    assert any("truncated" in f for f in failures)
    assert any("activation gate failed" in f for f in failures)
