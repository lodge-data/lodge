"""Tests for the DAG builder + topological sort + walks."""

from __future__ import annotations

import pytest

from backend.modules.asset_graph import (
    AssetCycleError,
    AssetNotFoundError,
    UnresolvedDepError,
    _clear_registry,
    asset,
    build_graph,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_registry()
    yield
    _clear_registry()


def _noop():
    return None


class TestBuildHappyPath:
    def test_empty_registry_produces_empty_graph(self) -> None:
        g = build_graph()
        assert g.topological == ()
        assert g.defs == {}

    def test_linear_chain_topologically_ordered(self) -> None:
        @asset(key="a")
        def _a():
            return _noop()

        @asset(key="b", deps=["a"])
        def _b():
            return _noop()

        @asset(key="c", deps=["b"])
        def _c():
            return _noop()

        g = build_graph()
        assert g.topological == ("a", "b", "c")

    def test_diamond_produces_valid_order(self) -> None:
        # a → b, a → c, b → d, c → d. b and c both depend only on
        # a; either order is valid topologically. Our tie-break
        # makes the order deterministic (lexicographic).
        @asset(key="a")
        def _a():
            return None

        @asset(key="b", deps=["a"])
        def _b():
            return None

        @asset(key="c", deps=["a"])
        def _c():
            return None

        @asset(key="d", deps=["b", "c"])
        def _d():
            return None

        g = build_graph()
        assert g.topological == ("a", "b", "c", "d")


class TestCycleDetection:
    def test_two_node_cycle_raises(self) -> None:
        @asset(key="a", deps=["b"])
        def _a():
            return None

        @asset(key="b", deps=["a"])
        def _b():
            return None

        with pytest.raises(AssetCycleError) as exc:
            build_graph()
        # Both nodes must appear in the reported cycle.
        assert "a" in exc.value.cycle
        assert "b" in exc.value.cycle

    def test_three_node_cycle_raises(self) -> None:
        @asset(key="a", deps=["c"])
        def _a():
            return None

        @asset(key="b", deps=["a"])
        def _b():
            return None

        @asset(key="c", deps=["b"])
        def _c():
            return None

        with pytest.raises(AssetCycleError):
            build_graph()


class TestMissingDep:
    def test_unknown_dep_raises_named_error(self) -> None:
        @asset(key="consumer", deps=["does_not_exist"])
        def _c():
            return None

        with pytest.raises(UnresolvedDepError) as exc:
            build_graph()
        assert exc.value.asset_key == "consumer"
        assert exc.value.missing == "does_not_exist"


class TestWalks:
    def _seed(self):
        # Shape:  a → b → d
        #             ↘
        #              c → e
        @asset(key="a")
        def _a():
            return None

        @asset(key="b", deps=["a"])
        def _b():
            return None

        @asset(key="c", deps=["b"])
        def _c():
            return None

        @asset(key="d", deps=["b"])
        def _d():
            return None

        @asset(key="e", deps=["c"])
        def _e():
            return None

        return build_graph()

    def test_upstream_transitive_in_topo_order(self) -> None:
        g = self._seed()
        # e's transitive upstream: c, b, a — topo order is a,b,c.
        assert g.upstream("e") == ("a", "b", "c")

    def test_upstream_direct_only(self) -> None:
        g = self._seed()
        assert g.upstream("e", transitive=False) == ("c",)

    def test_downstream_transitive(self) -> None:
        g = self._seed()
        # a's downstream: b, c, d, e — topo order preserved.
        assert g.downstream("a") == ("b", "c", "d", "e")

    def test_downstream_leaf_is_empty(self) -> None:
        g = self._seed()
        assert g.downstream("e") == ()
        assert g.downstream("d") == ()

    def test_walk_unknown_key_raises(self) -> None:
        g = self._seed()
        with pytest.raises(AssetNotFoundError):
            g.upstream("not_registered")


class TestExplicitDefs:
    def test_subset_build_from_iterable(self) -> None:
        # Passing a custom iterable skips the registry — useful
        # for scoping to a group in the admin UI.
        @asset(key="a")
        def _a():
            return None

        @asset(key="b", deps=["a"])
        def _b():
            return None

        from backend.modules.asset_graph import get_asset

        g = build_graph([get_asset("a")])
        assert g.topological == ("a",)
        # 'b' isn't part of this graph — not in defs.
        assert "b" not in g.defs


class TestConstructionInvariant:
    def test_mismatched_topological_and_defs_rejected(self) -> None:
        # Direct construction that drifts fields must fail at
        # construction, not inside a later BFS lookup.
        from backend.modules.asset_graph import AssetDefinition, AssetGraph, AssetGraphError

        defn = AssetDefinition(key="a", compute=_noop)
        with pytest.raises(AssetGraphError, match="same keys"):
            AssetGraph(
                topological=("a", "b"),
                defs={"a": defn},  # 'b' missing
                deps_of={"a": frozenset()},
                dependents_of={"a": frozenset()},
            )


class TestDeterministicOrdering:
    def test_multiple_roots_sorted_by_key(self) -> None:
        # Three independent roots — all become ready at the same
        # time in Kahn's. The lexicographic tie-break must
        # produce a stable order so repeated builds don't churn
        # downstream caches.
        @asset(key="z")
        def _z():
            return None

        @asset(key="a")
        def _a():
            return None

        @asset(key="m")
        def _m():
            return None

        g = build_graph()
        assert g.topological == ("a", "m", "z")
