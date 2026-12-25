"""Activation-gate ownership for source-defined resolution contracts.

A tabular mapping states a handful of activation gates (see
``source_contracts._activation_gate_config``). The admin surface states more:
every operator update passes through ``default_activation_gate_config_for_strategy``,
which writes ``max_duplicate_block_size`` and ``max_candidate_pairs_considered``
whether or not the operator touched them. The source sync used to treat the
whole gate dict as source-owned, so the first refresh after any operator edit
saw a mismatch on keys the source never states and minted a version that
stripped them. The next operator edit put them back, and the next refresh took
them away again: each round was a silent version, and one could kill
a running resolution run.

The rule now: the source owns exactly the gate keys it states. A key it does
not state, and did not state on the version in force, belongs to the operator
and is carried forward. A key the source stated last time and has stopped
stating is the source's to withdraw, so it is not carried.
"""

from __future__ import annotations

from dataclasses import replace

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    CompiledSourceIdentityContract,
)


def preserve_operator_activation_gates(
    current: EntityResolutionContract,
    desired: CompiledSourceIdentityContract,
) -> CompiledSourceIdentityContract:
    """``desired`` with the operator's gate keys from ``current`` carried in."""

    source_keys = set(desired.activation_gate_config) | _source_stated_gate_keys(current)
    operator_gates = {
        key: value
        for key, value in (current.activation_gate_config or {}).items()
        if key not in source_keys
    }
    # Nothing to carry: hand back ``desired`` itself rather than an equal copy.
    if not operator_gates:
        return desired
    return replace(
        desired,
        activation_gate_config={**operator_gates, **desired.activation_gate_config},
    )


def _source_stated_gate_keys(contract: EntityResolutionContract) -> set[str]:
    """Gate keys the source definitions behind ``contract`` stated."""

    fragments = (contract.metadata_json or {}).get("source_definition_fragments") or []
    return {
        key
        for fragment in fragments
        if isinstance(fragment, dict) and isinstance(fragment.get("activation_gate_config"), dict)
        for key in fragment["activation_gate_config"]
    }
