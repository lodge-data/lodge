import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as cc
import backend.modules.ontology.identity_resolution.runs.runs as rr
from backend.models.knowledge.identity_resolution import EntityResolutionCandidate
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.stress_fixture import (
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)


def _patch_name_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Categorical adjudicator stand-in keyed on canonical-name identity.

    The fixture builds four organization groups of two records each. Three
    groups are exact-name duplicates (``Stress Probabilistic Organization N``);
    the fourth is a near-duplicate review group (``Research Center`` vs
    ``Research Centre``). The fake judge rules identical-name pairs
    ``same_entity`` (-> auto_merge) and the name-variant pair
    ``insufficient_context`` (-> review), reproducing the fixture's intended
    3 auto-merges + 1 review without any numeric threshold.
    """

    def _fake_judge(session, *, entities, pair_keys, **_kwargs):
        by_id = {str(entity.id): entity for entity in entities}
        outcomes = {}
        for key in pair_keys:
            left_id, right_id = key.split(":")
            left = by_id[left_id]
            right = by_id[right_id]
            if left.canonical_name == right.canonical_name:
                outcomes[key] = PairResolution(SAME_ENTITY, 0.99, "identical canonical name")
            else:
                outcomes[key] = PairResolution(INSUFFICIENT_CONTEXT, 0.5, "canonical-name variant")
        return PairResolutionResult(outcomes=outcomes, scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE)

    monkeypatch.setattr(rr, "adjudicator_available", lambda session: True)
    monkeypatch.setattr(cc, "run_llm_judge_pair_scores", _fake_judge)


def test_stress_fixture_exercises_probabilistic_identifier_poor_resolution(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_name_judge(monkeypatch)
    payload = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-probabilistic-linkage",
            author_groups=1,
            author_duplicates=1,
            publication_groups=1,
            publication_duplicates=1,
            institution_groups=1,
            institution_duplicates=1,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            probabilistic_groups=4,
            probabilistic_duplicates=2,
            probabilistic_review_groups=1,
        ),
    )
    contract_payload = payload["contracts"][STRESS_PROBABILISTIC_ORGANIZATION]

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract_payload["id"],
        apply_auto_merge=True,
        compile_graph_revision=False,
    )
    counts = result.run.counts or {}
    candidate_summary = (result.run.metadata_json or {})["candidate_summary"]
    assert "splink" not in candidate_summary
    probabilistic_summary = candidate_summary["probabilistic"]
    candidate_storage = candidate_summary["candidate_storage"]

    assert contract_payload["strategy"] == "probabilistic_auto"
    assert counts["entities_scanned"] == 8
    assert counts["candidates_generated"] == 4
    assert counts["auto_merge"] == 3
    assert counts["review"] == 1
    assert counts["review_samples_stored"] == 1
    assert counts["candidates_stored"] == 1
    assert counts["candidates_compacted"] == 3
    assert counts["candidate_pairs_considered"] == 4
    assert counts["activation_gate_status"] == "pass"
    assert counts["graph_changing_decisions"] == 3
    assert probabilistic_summary["candidate_pairs_truncated"] is False
    assert probabilistic_summary["stored_candidates"] == 4
    assert probabilistic_summary["stored_candidates_before_compaction"] == 4
    assert probabilistic_summary["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE
    assert sum(probabilistic_summary["source_kind_counts"].values()) == 4
    assert "heuristic_auto" not in probabilistic_summary["source_kind_counts"]
    assert candidate_storage["generated"] == 4
    assert candidate_storage["stored_before_compaction"] == 4
    assert candidate_storage["retained"] == 1
    assert candidate_storage["retained_after_compaction"] == 1
    assert candidate_storage["compacted"] == 3

    candidates = db_session.exec(
        select(EntityResolutionCandidate)
        .where(col(EntityResolutionCandidate.run_id) == result.run.id)
        .order_by(col(EntityResolutionCandidate.score).desc())
    ).all()
    assert len(candidates) == 1
    assert candidates[0].action == "review"
    assert candidates[0].source_kind.endswith("_sample")
