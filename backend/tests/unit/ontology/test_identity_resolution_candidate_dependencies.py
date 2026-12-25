"""Focused contracts for candidate dependency injection and policy caching."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.modules.ontology.identity_resolution.candidates import (
    blocking_lanes,
)
from backend.modules.ontology.identity_resolution.candidates import (
    pair_policy_cache as policy_module,
)
from backend.modules.ontology.identity_resolution.candidates import (
    probabilistic_orchestration as orchestration,
)
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.pair_policy_cache import (
    PairPolicyCache,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_orchestration import (
    probabilistic_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    CandidateSourceContractPolicy,
)

pytestmark = pytest.mark.unit


def test_pair_policy_rules_are_derived_once_per_endpoint_type(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    def _rules(**kwargs):
        calls.append((kwargs["left_entity_type"], kwargs["right_entity_type"]))
        return []

    monkeypatch.setattr(policy_module, "pair_property_conflict_rules", _rules)
    cache = PairPolicyCache(
        contract=SimpleNamespace(entity_type_name="*", cannot_link_rules=[]),
        roles_by_type={},
        source_asset_conflicts_by_type={},
        strategies_by_type={},
        property_rules_by_type={},
    )

    assert cache.property_rules(("food_facility", "organization")) == []
    assert cache.property_rules(("food_facility", "organization")) == []
    assert calls == [("food_facility", "organization")]


def test_loaded_source_policy_bypasses_orchestration_loader(monkeypatch) -> None:
    scope = SimpleNamespace(all_world=True, comparable=set())
    monkeypatch.setattr(orchestration, "candidate_type_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(
        blocking_lanes,
        "estimate_blocked_pair_upper_bound",
        lambda *_args, **_kwargs: 0,
    )
    monkeypatch.setattr(
        blocking_lanes,
        "_blocked_candidate_pairs_from_db",
        lambda *_args, **_kwargs: BlockedCandidatePairsResult(
            pair_keys=[], entity_ids=set(), stats={}
        ),
    )
    monkeypatch.setattr(
        blocking_lanes,
        "_embedding_candidate_result",
        lambda *_args, **_kwargs: None,
    )
    source_policy = CandidateSourceContractPolicy(
        blocking_namespaces=set(),
        hard_namespaces=set(),
        weak_namespaces=set(),
        concrete_roles={},
        concrete_source_asset_conflicts={},
        concrete_strategies={},
        blocking_property_rules=[],
        concrete_property_rules={},
    )

    result = probabilistic_candidates_from_db(
        object(),
        run=SimpleNamespace(tenant_id=None, project_id=uuid4()),
        contract=SimpleNamespace(
            entity_type_name="organization",
            splink_blocking_config={"allow_sql_only_blocking": True},
            candidate_storage_policy={},
        ),
        pair_actions={},
        score_and_classify_pairs=lambda *_args, **_kwargs: None,
        source_policy=source_policy,
        source_policy_loader=lambda *_args, **_kwargs: pytest.fail(
            "an injected source policy must not be loaded again"
        ),
    )

    assert result.stats["candidate_pairs"] == 0
