"""The frontier is the cost; the reservoir is not. Pin both.

Confusing the two is not hypothetical: a live archive run was configured with
embedding_top_k=50 on the theory that it was the cost driver. It was not --
that raised the reservoir to 5x its calibrated value while the frontier, and
therefore the runtime, was untouched. See embedding_lane for which is which.
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _EMBEDDING_SAFETY_CAP_CEILING,
    DEFAULT_EMBEDDING_FRONTIER_K,
    DEFAULT_EMBEDDING_TOP_K,
    _effective_embedding_frontier_k,
    _effective_embedding_reservoir_ceiling,
    _effective_embedding_safety_cap,
)


def test_frontier_default_is_the_cost_bound() -> None:
    """Raising this silently multiplies every run's GPU cost."""

    assert DEFAULT_EMBEDDING_FRONTIER_K == 3


def test_reservoir_default_stays_at_the_ceiling() -> None:
    """The reservoir is cheap, so it does not get a thrifty default.

    Lowering it saves no scoring and only forces additional fixpoint passes.
    """

    assert _effective_embedding_reservoir_ceiling({}) == _EMBEDDING_SAFETY_CAP_CEILING


def test_default_reservoir_can_fill_the_default_frontier() -> None:
    """The shipped pair has to work together, whatever each is tuned to.

    Only the defaults are asserted. A contract that lowers
    embedding_reservoir_ceiling below its frontier really can starve it -- the
    persist-time validator cross-checks the ceiling against top_k, not against
    frontier_k -- so this is not stated as a general invariant.
    """

    assert _effective_embedding_safety_cap({}, 1) >= _effective_embedding_frontier_k({})


def test_top_k_keeps_its_calibrated_value() -> None:
    """recall@10 >= 0.9988 was measured at this k on encoder-v2 ckpt-1000."""

    assert DEFAULT_EMBEDDING_TOP_K == 10


def test_contract_values_still_win_over_defaults() -> None:
    """Defaults are for contracts that say nothing, not a ceiling on tuning."""

    assert _effective_embedding_frontier_k({"embedding_frontier_k": 12}) == 12
    assert _effective_embedding_safety_cap({"embedding_top_k": 40}, 1) == 40


def test_reservoir_escalates_with_the_multiplier_but_respects_the_cap() -> None:
    """The fixpoint controller grows the reservoir; the hard ceiling binds."""

    assert _effective_embedding_safety_cap({"embedding_top_k": 10}, 4) == 40
    assert (
        _effective_embedding_safety_cap({"embedding_top_k": 10}, 10_000)
        == _EMBEDDING_SAFETY_CAP_CEILING
    )
