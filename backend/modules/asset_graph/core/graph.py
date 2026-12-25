"""Asset DAG construction + traversal.

:func:`build_graph` snapshots the registry into an
:class:`AssetGraph` — an immutable structure the scheduler +
backfill tooling reason over. Building is O(V + E) and cycle-
safe: missing deps and cycles both raise with named errors
rather than producing a half-valid graph.

Design choices:

- **Deps reference keys, not definitions.** A def's ``deps``
  frozenset is plain strings; the graph looks them up. That keeps
  the decorator decoupled from import ordering — dep-resolution
  is left to this layer deliberately. The tradeoff is a
  registry-snapshot pass to validate every dep exists, which this
  module owns.
- **Topological sort is Kahn's algorithm** — deterministic
  ordering tie-broken by key ASC so builds are reproducible
  across invocations (Python's dict iteration order is stable
  but sorting the queue guarantees it across module re-imports).
- **Walks return keys, not defs.** Callers that need the def
  look it up via ``get_asset`` or the graph's built-in lookup.
  Returning strings keeps the walk result serializable (useful
  for API responses, caching).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Iterable, Optional

from backend.modules.asset_graph.core.registry import (
    AssetGraphError,
    AssetNotFoundError,
    all_assets,
)
from backend.modules.asset_graph.core.types import AssetDefinition, AssetKey


class AssetCycleError(AssetGraphError):
    """Raised when :func:`build_graph` detects a dependency cycle.

    Carries the offending cycle as a key tuple in declaration
    order so operators can read the traceback and identify the
    offending edge without digging."""

    def __init__(self, cycle: tuple[AssetKey, ...]):
        self.cycle = cycle
        super().__init__(f"Dependency cycle detected: {' -> '.join(cycle)}")


class UnresolvedDepError(AssetGraphError):
    """Raised when an asset declares a dep on a key that isn't
    in the registry. Surfaces both the offending asset and the
    missing dep so the message is actionable."""

    def __init__(self, asset_key: AssetKey, missing: AssetKey):
        self.asset_key = asset_key
        self.missing = missing
        super().__init__(f"Asset {asset_key!r} depends on unknown key {missing!r}")


@dataclass(frozen=True)
class AssetGraph:
    """Immutable snapshot of the asset graph.

    The two adjacency maps are upstream-keyed (``deps_of[a]`` =
    what ``a`` reads) and downstream-keyed (``dependents_of[a]``
    = what reads ``a``). Callers do O(1) neighbor lookups in
    either direction — scheduler walks upstream for "materialize
    these first," backfill walks downstream for "these depend on
    what I just re-materialized."
    """

    # All keys in topological order. Tie-broken by key ASC so two
    # graphs with identical edges produce identical ordering even
    # across Python runtime re-imports.
    topological: tuple[AssetKey, ...]
    # Fast lookup — same objects as the registry reference, but
    # scoped to the keys this graph was built from.
    defs: dict[AssetKey, AssetDefinition]
    deps_of: dict[AssetKey, frozenset[AssetKey]]
    dependents_of: dict[AssetKey, frozenset[AssetKey]]

    def __post_init__(self) -> None:
        # The public constructor is ``build_graph`` which
        # populates all four fields consistently. A caller who
        # constructs ``AssetGraph(...)`` directly (tests, future
        # serde code) could drift the fields out of sync — e.g.
        # a key in ``defs`` but missing from ``topological``,
        # which would make ``_walk``'s ``order[k]`` lookup fail
        # with an opaque KeyError deep in the BFS. Validate at
        # construction so the error message anchors at the
        # caller, not the traversal.
        topo_set = set(self.topological)
        defs_set = set(self.defs)
        if topo_set != defs_set:
            raise AssetGraphError(
                f"AssetGraph topological ({sorted(topo_set)}) "
                f"and defs ({sorted(defs_set)}) must contain the "
                "same keys"
            )

    def upstream(self, key: AssetKey, *, transitive: bool = True) -> tuple[AssetKey, ...]:
        """Every asset ``key`` reads from (direct or, by default,
        transitive). The result is topologically ordered so
        consumers can iterate it and materialize in order without
        a second sort.

        Used by the scheduler to answer "what must run first so
        that ``key`` can be materialized with fresh inputs?"."""
        return self._walk(key, self.deps_of, transitive=transitive)

    def downstream(self, key: AssetKey, *, transitive: bool = True) -> tuple[AssetKey, ...]:
        """Every asset that reads from ``key`` (direct or
        transitive). Used by backfill ("I just re-materialized
        ``key``; here are the assets that now need to re-run")
        and by change-impact analysis."""
        return self._walk(key, self.dependents_of, transitive=transitive)

    def _walk(
        self,
        start: AssetKey,
        adjacency: dict[AssetKey, frozenset[AssetKey]],
        *,
        transitive: bool,
    ) -> tuple[AssetKey, ...]:
        if start not in self.defs:
            raise AssetNotFoundError(f"Key {start!r} not in this graph")
        direct = adjacency.get(start, frozenset())
        if not transitive:
            return tuple(sorted(direct))
        # BFS, visited-tracked to bound walks. Cycle-safe even
        # though ``build_graph`` proved the graph acyclic — the
        # visited guard also protects against diamond-shaped
        # topologies where a node appears via two paths.
        visited: set[AssetKey] = set()
        queue: deque[AssetKey] = deque(direct)
        while queue:
            node = queue.popleft()
            if node in visited:
                continue
            visited.add(node)
            queue.extend(adjacency.get(node, frozenset()))
        # Preserve topological ordering in the output so callers
        # can iterate upstream-first without resorting.
        order = {k: i for i, k in enumerate(self.topological)}
        return tuple(sorted(visited, key=lambda k: order[k]))


def build_graph(defs: Optional[Iterable[AssetDefinition]] = None) -> AssetGraph:
    """Snapshot the registry (or the provided defs iterable)
    into an immutable :class:`AssetGraph`.

    Validates that every declared dep exists in the snapshot +
    detects cycles via Kahn's algorithm. Raises
    :class:`UnresolvedDepError` or :class:`AssetCycleError`
    respectively; otherwise returns the graph ready for
    traversal.

    Defaults to the full registry. Tests + the future
    ``rebuild-on-deploy`` flow pass their own iterable so the
    graph can be built over a subset (e.g., one group) or an
    alternate registry.
    """
    defs_list = tuple(defs) if defs is not None else all_assets()
    defs_map = {d.key: d for d in defs_list}

    # Validate deps exist (fast fail — catches typos before we
    # do the more expensive cycle detection).
    for d in defs_list:
        for dep in d.deps:
            if dep not in defs_map:
                raise UnresolvedDepError(d.key, dep)

    # Kahn's algorithm. In-degree = count of deps. Pull nodes with
    # zero remaining in-degree into the topological order; decrement
    # their dependents. Ties broken by key ASC for determinism.
    in_degree: dict[AssetKey, int] = {k: len(defs_map[k].deps) for k in defs_map}
    dependents_of: dict[AssetKey, set[AssetKey]] = {k: set() for k in defs_map}
    for d in defs_list:
        for dep in d.deps:
            dependents_of[dep].add(d.key)

    ready = sorted(k for k, deg in in_degree.items() if deg == 0)
    topo: list[AssetKey] = []
    while ready:
        node = ready.pop(0)
        topo.append(node)
        # Sort dependents so ordering stays deterministic across
        # runs even when multiple nodes become ready at once.
        for dependent in sorted(dependents_of[node]):
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                # Insert-sorted into ready keeps the queue
                # lexicographic.
                _insert_sorted(ready, dependent)

    if len(topo) != len(defs_map):
        # Remaining nodes with non-zero in-degree form the cycle.
        cycle = _extract_cycle(defs_map, in_degree)
        raise AssetCycleError(cycle)

    return AssetGraph(
        topological=tuple(topo),
        defs=defs_map,
        deps_of={k: defs_map[k].deps for k in defs_map},
        dependents_of={k: frozenset(v) for k, v in dependents_of.items()},
    )


def _insert_sorted(lst: list[AssetKey], item: AssetKey) -> None:
    """O(n) insert that keeps the list sorted. Used by Kahn's
    queue — list is tiny in practice, so a bisect+insert isn't
    worth the ceremony."""
    for i, existing in enumerate(lst):
        if item < existing:
            lst.insert(i, item)
            return
    lst.append(item)


def _extract_cycle(
    defs_map: dict[AssetKey, AssetDefinition],
    in_degree: dict[AssetKey, int],
) -> tuple[AssetKey, ...]:
    """Find one concrete cycle among the non-zero-in-degree
    nodes. Not the shortest cycle — just one that demonstrates
    the problem. Good enough for the error message."""
    remaining = {k for k, deg in in_degree.items() if deg > 0}
    if not remaining:
        return ()
    start = min(remaining)
    path: list[AssetKey] = []
    visited: set[AssetKey] = set()
    node = start
    while node not in visited:
        visited.add(node)
        path.append(node)
        # Walk to any dep in ``remaining`` (i.e. not yet sorted
        # topologically). Pick deterministically — the lex-min
        # dep — so the reported cycle is stable across runs.
        # Frozenset iteration order isn't deterministic, so
        # picking the "first" dep would produce different error
        # messages for the same graph across invocations.
        candidates = sorted(d for d in defs_map[node].deps if d in remaining)
        if not candidates:
            # Shouldn't happen if in_degree accounting is correct,
            # but guard against pathological inputs.
            break
        node = candidates[0]
    # Trim the path so it STARTS at the cycle entry point (the
    # first time we revisit a node), then close the loop.
    if node in path:
        start_idx = path.index(node)
        cycle = path[start_idx:] + [node]
        return tuple(cycle)
    return tuple(path)


__all__ = [
    "AssetCycleError",
    "AssetGraph",
    "UnresolvedDepError",
    "build_graph",
]
