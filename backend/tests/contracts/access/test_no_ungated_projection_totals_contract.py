"""No response publishes a projection's raw counts.

``network_graph_projections`` stores ``node_count``, ``edge_count`` and
``community_count`` over the whole graph. Six surfaces published them as
``total_entities`` / ``total_relationships`` / ``communities_detected``, beside
payloads that omit or redact policy-denied rows -- so the count said what the rows
would not, and differencing it against a gated figure in the same response said
exactly how much was hidden. The embed route did it for **unauthenticated**
callers.

This is a contract rather than a route test on purpose. The embed and window
routes have no test infrastructure at all, so a behavioural test would cover one
site while this covers every present and future one: it fails if any production
module assigns a projection's count attribute to one of those three response keys.

Behaviour of the replacement lives in
``backend/tests/api/tabular/test_gated_projection_counts.py``.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

from backend.tests.contracts.access.production_sources import production_python_files

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]

# The response keys that describe how large a graph is.
TOTAL_KEYS = {
    "total_entities",
    "total_relationships",
    "communities_detected",
    # The binary header's spellings. The first version of this contract missed
    # them, and the packed embed evaded it on exactly these keys while the JSON
    # payload beside it was gated.
    "total_node_count",
    "total_edge_count",
    # And the projection's own column names, which a hand-rolled meta block reused
    # verbatim eight lines below a gated total in the publish adapter.
    "node_count",
    "edge_count",
    "community_count",
    # And the HTTP header spellings. A header is not a lesser channel: the packed
    # embed published the raw totals as response headers, so one ``curl -I``
    # retrieved what the payload took care to gate. The first version of this
    # contract only looked at payload keys and missed them.
    "X-Lodge-Network-Graph-Nodes",
    "X-Lodge-Network-Graph-Edges",
}

# The projection columns that count the ungated population.
RAW_COUNT_ATTRS = {"node_count", "edge_count", "community_count"}

# Scoped to response assembly. The projection's counts are legitimate everywhere
# else -- materialization writes them, the asset graph reports them, the scale
# probes diagnose them -- and flagging those would make this contract noise that
# gets suppressed rather than a rule that holds. What matters is the boundary where
# a figure reaches a caller.
#
# The binary BUILDERS are deliberately not in scope: they fill the packed header
# from the projection row for the authenticated artifact, and the public route
# overwrites those keys with gated values in ``_public_header``. That indirection is
# the reason the packed embed evaded the first version of this contract, so it is
# named here rather than left to be rediscovered.
RESPONSE_MODULE_PREFIXES = ("backend/api/", "backend/core/publishing/")


@functools.cache
def _offenders() -> list[str]:
    """Dict entries mapping a total key to a raw projection count attribute."""
    found: list[str] = []
    for path in production_python_files():
        relative = str(path.relative_to(REPO_ROOT))
        if not relative.startswith(RESPONSE_MODULE_PREFIXES):
            continue
        source = path.read_text(encoding="utf-8")
        if not any(key in source for key in TOTAL_KEYS):
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Dict):
                continue
            for key, value in zip(node.keys, node.values):
                if not (isinstance(key, ast.Constant) and key.value in TOTAL_KEYS):
                    continue
                # ``x.node_count`` anywhere in the value expression, which also
                # catches ``a if cond else b.node_count`` and ``int(x.node_count)``.
                for inner in ast.walk(value):
                    if isinstance(inner, ast.Attribute) and inner.attr in RAW_COUNT_ATTRS:
                        rel = path.relative_to(REPO_ROOT)
                        found.append(f"{rel}:{key.lineno}: {key.value} <- {ast.unparse(value)}")
                        break
    return found


def test_no_response_publishes_a_raw_projection_count() -> None:
    assert not _offenders(), (
        "These sites publish a projection's ungated count as a response total. Use "
        "backend.core.network.projections.gated_counts.gated_projection_counts, or "
        "report zero if the payload carries no data for a total to describe: "
        f"{_offenders()}"
    )


def test_the_gated_helper_is_what_the_surfaces_use() -> None:
    """Guards the contract above from passing vacuously.

    If the three keys were renamed, or the surfaces stopped emitting totals
    altogether, the check above would pass while nothing was gated. This asserts
    the replacement is actually wired into the routes that used to leak.
    """
    expected = {
        "backend/api/embeds/public_graph.py",
        "backend/api/network/projection_state.py",
        "backend/api/network/graph_build.py",
        "backend/api/network/geo.py",
        "backend/api/network/shortest_path.py",
        "backend/core/publishing/network.py",
    }
    users = {
        str(path.relative_to(REPO_ROOT))
        for path in production_python_files()
        if "gated_projection_counts" in path.read_text(encoding="utf-8")
    }
    missing = sorted(expected - users)
    assert not missing, (
        "These surfaces publish graph totals but no longer resolve them through "
        f"gated_projection_counts: {missing}"
    )
