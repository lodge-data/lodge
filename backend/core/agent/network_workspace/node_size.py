"""The ``node_size`` vocabulary network panes share with agents.

The frontend twin is ``frontend/src/modules/network-analysis/nodeSize.ts``.
``uniform`` (the default) draws every node the same size; ``connections`` sizes
a node by its relationship count; the rest size by that graph metric.
"""

from __future__ import annotations

from typing import Any

NODE_SIZES: tuple[str, ...] = (
    "uniform",
    "connections",
    "pagerank",
    "betweenness",
    "mention_count",
)

# Pane states saved before ``node_size`` existed carry only ``size_metric``,
# which every pane wrote unconditionally with its old ``pagerank`` default. A
# legacy ``pagerank`` therefore cannot be told apart from "never chose" and
# reads as ``uniform``. Every other legacy value was an explicit choice and is
# kept; ``degree`` was that field's spelling of ``connections``.
_LEGACY_SIZE_METRICS: dict[str, str] = {
    "degree": "connections",
    "betweenness": "betweenness",
    "mention_count": "mention_count",
}


def pane_node_size(state: dict[str, Any]) -> str:
    """The node size a saved pane state shows, in the ``node_size`` vocabulary."""
    node_size = state.get("node_size")
    if isinstance(node_size, str) and node_size in NODE_SIZES:
        return node_size
    legacy = state.get("size_metric")
    if isinstance(legacy, str):
        return _LEGACY_SIZE_METRICS.get(legacy, "uniform")
    return "uniform"
