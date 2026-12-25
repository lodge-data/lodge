"""Pure-math tests for agent search ranking: RRF fusion + ported prototype math."""

from __future__ import annotations

import uuid

import pytest

from backend.modules.search.agent_search.ranking import (
    diversified_ranking,
    graph_boosts,
    intent_boost,
    page_rank,
    query_tokens,
    rrf_fuse,
)

pytestmark = pytest.mark.unit


def _key(kind: str = "document") -> tuple[str, uuid.UUID]:
    return (kind, uuid.uuid4())


class TestRrfFusion:
    def test_agreement_across_sources_outranks_single_source_top(self) -> None:
        shared = _key()
        vector_only = _key()
        name_only = _key()
        fused, sources = rrf_fuse(
            {
                "vector": [vector_only, shared],
                "name_match": [name_only, shared],
            }
        )
        assert fused[shared] > fused[vector_only]
        assert fused[shared] > fused[name_only]
        assert sources[shared] == {"vector", "name_match"}
        assert sources[vector_only] == {"vector"}

    def test_empty_sources_degrade_to_remaining_list(self) -> None:
        only = _key()
        fused, sources = rrf_fuse({"name_match": [only]})
        assert set(fused) == {only}
        assert sources[only] == {"name_match"}

    def test_no_sources_is_empty(self) -> None:
        fused, sources = rrf_fuse({})
        assert fused == {}
        assert sources == {}


class TestGraphMath:
    def test_graph_boost_introduces_unmatched_neighbor(self) -> None:
        matched = _key()
        neighbor = _key("entity")
        second_hop = _key("datatable")
        graph = {
            matched: {neighbor: 0.8},
            neighbor: {matched: 0.8, second_hop: 0.5},
            second_hop: {neighbor: 0.5},
        }
        boosts = graph_boosts({matched: 1.0}, graph)
        assert boosts[neighbor] == pytest.approx(0.8 * 0.32)
        assert boosts[second_hop] == pytest.approx(0.8 * 0.5 * 0.08)
        assert matched not in boosts

    def test_page_rank_favors_connected_nodes(self) -> None:
        hub = _key()
        spoke_a = _key("entity")
        spoke_b = _key("entity")
        isolated = _key("datatable")
        graph = {
            hub: {spoke_a: 1.0, spoke_b: 1.0},
            spoke_a: {hub: 1.0},
            spoke_b: {hub: 1.0},
            isolated: {},
        }
        ranks = page_rank([hub, spoke_a, spoke_b, isolated], graph)
        assert ranks[hub] > ranks[spoke_a]
        assert ranks[spoke_a] > ranks[isolated]


class TestIntentAndDiversity:
    def test_intent_boost_absolute(self) -> None:
        toks = query_tokens("show the network graph connecting suppliers")
        assert intent_boost("network_workspace", toks) == 45.0
        assert 0 < intent_boost("entity", toks) < 45.0
        assert intent_boost("document", toks) == 0.0

    def test_diversified_ranking_penalizes_repeated_kind(self) -> None:
        doc_a, doc_b, table = _key(), _key(), _key("datatable")
        scored = [
            (doc_a, 1.00, ("lexical",), None),
            (doc_b, 0.99, ("lexical",), None),
            (table, 0.97, ("lexical",), None),
        ]
        names = {doc_a: "a", doc_b: "b", table: "c"}
        ranked = diversified_ranking(scored, names)
        # The table jumps ahead of the second document despite the lower
        # raw score, because documents were already represented.
        assert [item[0] for item in ranked] == [doc_a, table, doc_b]
