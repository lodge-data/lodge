"""Statistical scoring and its LLM fallback honor the same contract."""

from types import SimpleNamespace

import pytest
from lodge_linkage.comparisons import LEVEL_DISAGREE, LEVEL_EXACT

from backend.modules.ontology.identity_resolution.candidates import adjudication as dispatch
from backend.modules.ontology.identity_resolution.candidates.llm_judge_dispatch import (
    run_llm_judge_pair_scores,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    compare_pair,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY, PairResolution
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError
from backend.tests.unit.agent.llm_judge_test_helpers import FakeClient, entity, pair_key, patch_llm


def test_statistical_comparisons_share_aliases_and_only_tail_reaches_pinned_judge(monkeypatch):
    a, b, c = entity("North Club"), entity("North Club"), entity("North Athletic Club")
    a.properties = {"category": "alpha"}
    b.properties = {"category": "A"}
    c.properties = {"category": "beta"}
    first, tail = pair_key(a, b), pair_key(a, c)
    contract = SimpleNamespace(
        tenant_id=None,
        project_id=a.id,
        entity_type_name="organization",
        metadata_json={
            "llm_judge_model": "selected-model",
            "binary_fs_scorer": {
                "enabled": True,
                "acknowledged_binary_entity_type": True,
                "comparisons": [{"field": "canonical_name"}, {"field": "category"}],
            },
        },
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": "category",
                "required": True,
                "value_aliases": {"alpha": "a", "beta": "b"},
            }
        ],
        review_mode="llm",
    )
    calls = []

    def statistical(**kwargs):
        snapshots = [kwargs["entity_snapshot"](item) for item in kwargs["entities"]]
        assert compare_pair(snapshots[0], snapshots[1], kwargs["config"].comparisons) == (
            LEVEL_EXACT,
            LEVEL_EXACT,
        )
        different = compare_pair(snapshots[0], snapshots[2], kwargs["config"].comparisons)
        assert different[1] == LEVEL_DISAGREE
        assert a.properties == {"category": "alpha"}
        assert b.properties == {"category": "A"}
        calls.append("statistical")
        return PairResolutionResult(
            outcomes={first: PairResolution(SAME_ENTITY, 0.999)},
            scoring_backend="probabilistic_fs",
        )

    def judge(_session, **kwargs):
        assert kwargs["pair_keys"] == {tail}
        assert kwargs["required_model"] == "selected-model"
        calls.append("judge")
        return PairResolutionResult(
            outcomes={tail: PairResolution(SAME_ENTITY, 0.99)},
            scoring_backend="llm_judge",
        )

    def unexpected(*args, **kwargs):
        raise AssertionError("An unconfigured scorer must not run")

    dependencies = dispatch.AdjudicationDependencies(
        learned_scorer_remote_url=lambda: None,
        learned_scorer_model_path=lambda _contract: None,
        learned_scorer_render_version=unexpected,
        validate_remote_scorer_contract=unexpected,
        remote_scorer_outcome_thresholds=unexpected,
        run_learned_pair_scores=unexpected,
        run_llm_judge_pair_scores=judge,
    )
    monkeypatch.setattr(dispatch, "run_binary_fs_pair_scores", statistical)
    monkeypatch.setattr(dispatch, "_withhold_non_discriminative", lambda *args, **kwargs: set())
    monkeypatch.setattr(
        dispatch,
        "restamp_or_release_stale_fs_rejections",
        lambda _session, **kwargs: kwargs["outcomes"],
    )
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.scoring_models.resolution_scorer_url",
        lambda *args, **kwargs: None,
    )
    result = dispatch.adjudicate_pairs(
        object(),
        contract=contract,
        entities=[a, b, c],
        scoreable_keys={first, tail},
        dependencies=dependencies,
    )
    assert result is not None
    assert set(result[0]) == {first, tail}
    assert calls == ["statistical", "judge"]


@pytest.mark.parametrize("required,allowed", [("gpt-5.3-codex", True), ("different-model", False)])
def test_model_pin_is_checked_before_any_generation(monkeypatch, required, allowed):
    a, b = entity("A"), entity("B")
    client = FakeClient(lambda _: (SAME_ENTITY, 0.99))
    patch_llm(monkeypatch, client)
    kwargs = {"entities": [a, b], "pair_keys": {pair_key(a, b)}, "required_model": required}
    if allowed:
        assert run_llm_judge_pair_scores(object(), **kwargs) is not None
        assert client.calls > 0
    else:
        with pytest.raises(AdjudicatorFailedError, match="contract requires"):
            run_llm_judge_pair_scores(object(), **kwargs)
        assert client.calls == 0
