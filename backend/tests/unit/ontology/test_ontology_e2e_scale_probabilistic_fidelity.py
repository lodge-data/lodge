from collections.abc import Iterable

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.harness import (
    OntologyE2EScaleHarnessConfig,
    run_ontology_e2e_scale_harness,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.stress_fixture import OntologyStressFixtureConfig
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)

pytestmark = pytest.mark.usefixtures("acting_admin")


def _patch_group_index_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wire the categorical adjudicator the probabilistic contract now requires.

    There is no numeric scorer any more: a probabilistic run is adjudicated by the
    served M3 reranker or the configured LLM judge. The stress fixture stamps each
    organization with its source ``group_index``, so a faithful oracle answers
    ``same_entity`` for two rows from the same source group and ``distinct``
    otherwise -- the ground truth the fidelity validation checks against. The
    structural same-name/weak-identifier guards (unchanged by the cutover) still
    hold the review/pseudonym groups out of auto-merge, so this oracle exercises
    exactly those guards rather than bypassing them.
    """

    def _fake_judge(
        _session: object,
        *,
        entities: Iterable[Entity],
        pair_keys: set[str],
        tenant_id: object = None,
    ) -> PairResolutionResult:
        group_by_id = {
            str(entity.id): (entity.properties or {}).get("group_index") for entity in entities
        }
        outcomes: dict[str, PairResolution] = {}
        for key in pair_keys:
            left, right = key.split(":")
            left_group = group_by_id.get(left)
            right_group = group_by_id.get(right)
            same_group = left_group is not None and left_group == right_group
            outcomes[key] = PairResolution(
                SAME_ENTITY if same_group else DISTINCT,
                0.95,
                "same source group" if same_group else "different source groups",
            )
        return PairResolutionResult(outcomes=outcomes, scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE)

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _fake_judge)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)


def test_e2e_scale_harness_validates_probabilistic_source_group_fidelity(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_group_index_judge(monkeypatch)
    payload = run_ontology_e2e_scale_harness(
        db_session,
        config=OntologyE2EScaleHarnessConfig(
            stress_fixture=OntologyStressFixtureConfig(
                project_id=project.id,
                batch_tag="unit-probabilistic-fidelity",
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
            sample_size=2,
            audit_limit=5,
        ),
    )

    assert payload["gate_status"] == "fail"
    assert "identity resolution accuracy gate failed" in payload["gate_failures"]
    assert any("review candidates unresolved" in failure for failure in payload["gate_failures"])
    assert payload["active_counts"][STRESS_PROBABILISTIC_ORGANIZATION] == 5

    fidelity = payload["resolution_fidelity_validation"]
    assert fidelity["probabilistic_entity_type"] == STRESS_PROBABILISTIC_ORGANIZATION
    assert fidelity["probabilistic_entity_count"] == 8
    assert fidelity["probabilistic_source_groups"] == 4
    assert fidelity["probabilistic_auto_groups"] == 3
    assert fidelity["probabilistic_review_groups"] == 1
    assert fidelity["split_probabilistic_auto_groups"] == 0
    assert fidelity["overmerged_probabilistic_review_groups"] == 0
    assert fidelity["cross_group_probabilistic_canonical_clusters"] == 0


def test_e2e_scale_harness_blocks_partial_auto_merge_in_ambiguous_weak_blocks(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_group_index_judge(monkeypatch)
    payload = run_ontology_e2e_scale_harness(
        db_session,
        config=OntologyE2EScaleHarnessConfig(
            stress_fixture=OntologyStressFixtureConfig(
                project_id=project.id,
                batch_tag="unit-probabilistic-ambiguous-weak-block",
                author_groups=1,
                author_duplicates=1,
                publication_groups=1,
                publication_duplicates=1,
                institution_groups=1,
                institution_duplicates=1,
                relationships=0,
                derived_mentions=0,
                probabilistic_groups=2,
                probabilistic_duplicates=3,
                probabilistic_review_groups=1,
            ),
            sample_size=2,
            audit_limit=5,
        ),
    )

    assert payload["gate_status"] == "fail"
    assert "identity resolution accuracy gate failed" in payload["gate_failures"]
    assert any("review candidates unresolved" in failure for failure in payload["gate_failures"])
    assert payload["active_counts"][STRESS_PROBABILISTIC_ORGANIZATION] == 4

    fidelity = payload["resolution_fidelity_validation"]
    assert fidelity["split_probabilistic_auto_groups"] == 0
    assert fidelity["overmerged_probabilistic_review_groups"] == 0
    assert fidelity["cross_group_probabilistic_canonical_clusters"] == 0

    probabilistic_row = next(
        row
        for row in payload["resolution"]
        if row["entity_type"] == STRESS_PROBABILISTIC_ORGANIZATION
    )
    reasons = probabilistic_row["candidate_summary"]["probabilistic"]["auto_merge_blocked_reasons"]
    assert reasons["ambiguous_weak_identifier_name_block"] >= 1
