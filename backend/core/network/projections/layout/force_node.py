"""Run batches of d3-force simulations in the pinned Node ``d3-force-3d``."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess  # nosec B404
from pathlib import Path

import numpy as np

from backend.core.network.projections.contracts import (
    _D3_FORCE_LAYOUT_SCRIPT,
    _D3_FORCE_NODE_BINARY_ENV,
    _D3_FORCE_NODE_DEADLINE_FLOOR_SECONDS,
    _D3_FORCE_NODE_HEAP_MB,
    _D3_FORCE_NODE_MIN_TIMEOUT_SECONDS,
    _D3_FORCE_NODE_MODULES_ENV,
    _D3_FORCE_NODE_SECONDS_PER_MILLION_NODE_TICKS,
)
from backend.core.network.projections.layout.force_payload import (
    ForceGraph,
    ForcePayloadError,
    decode_force_response,
    encode_force_request,
)
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadlineExceeded,
    active_graph_deadline,
)

logger = logging.getLogger(__name__)


def node_force_batch(graphs: list[ForceGraph]) -> list[np.ndarray] | None:
    """Simulate every graph in one Node process, or ``None`` if that is not possible.

    ``None`` means "the JS engine did not answer" -- a missing Node runtime, a
    crash, a timeout, or an unreadable response. It never means "the layout is
    bad"; callers decide what to do without a physics result.
    """

    if not graphs:
        return []
    node_binary = os.environ.get(_D3_FORCE_NODE_BINARY_ENV) or shutil.which("node")
    if not node_binary:
        return None

    env = os.environ.copy()
    _set_default_d3_node_modules(env)
    request = encode_force_request(graphs)
    timeout = node_force_timeout_seconds(graphs)
    try:
        # shell=False, a repo-owned script path, binary stdin, and a timeout.
        result = subprocess.run(  # nosec B603
            [
                node_binary,
                f"--max-old-space-size={_D3_FORCE_NODE_HEAP_MB}",
                str(_D3_FORCE_LAYOUT_SCRIPT),
            ],
            input=request,
            capture_output=True,
            check=False,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning(
            "Node d3-force layout process failed for %d graphs / %d nodes after %.0fs",
            len(graphs),
            sum(graph.node_count for graph in graphs),
            timeout,
            exc_info=True,
        )
        return None
    if result.returncode != 0:
        logger.warning(
            "Node d3-force layout returned %s: %s",
            result.returncode,
            result.stderr.decode("utf-8", "replace").strip()[:1000],
        )
        return None
    try:
        return decode_force_response(result.stdout, graphs)
    except ForcePayloadError:
        logger.warning("Node d3-force layout emitted an unreadable response", exc_info=True)
        return None


def node_force_timeout_seconds(graphs: list[ForceGraph]) -> float:
    """Give the engine time proportional to the work, never past the run budget.

    A fixed cap cannot serve both a 40-node component and a 900k-node refinement
    level. The estimate is linear in node-ticks with generous headroom; the
    graph execution deadline, when one is active, is the real ceiling.

    An exhausted budget raises instead of clamping. Starting the engine with a
    second to live guarantees a timeout, and a timeout reads to the caller as
    "no Node engine here", which sends the whole batch to the O(n^2) Python
    solver -- uninterruptible except at SQL boundaries, and beginning its work
    after the deadline it was supposed to respect had already passed.
    """

    node_ticks = sum(graph.node_count * max(1, graph.iterations) for graph in graphs)
    estimate = _D3_FORCE_NODE_SECONDS_PER_MILLION_NODE_TICKS * node_ticks / 1_000_000.0
    timeout = max(_D3_FORCE_NODE_MIN_TIMEOUT_SECONDS, estimate)
    deadline = active_graph_deadline()
    if deadline is not None:
        remaining = deadline.remaining_seconds()
        if remaining < _D3_FORCE_NODE_DEADLINE_FLOOR_SECONDS:
            raise GraphExecutionDeadlineExceeded(
                f"graph execution budget has {remaining:.1f}s left, "
                f"below the {_D3_FORCE_NODE_DEADLINE_FLOOR_SECONDS:.0f}s floor the "
                f"d3-force layout needs to start"
            )
        timeout = min(timeout, remaining)
    return timeout


def _set_default_d3_node_modules(
    env: dict[str, str],
    *,
    search_from: Path | None = None,
) -> None:
    if env.get(_D3_FORCE_NODE_MODULES_ENV):
        return
    # Walk ancestors instead of counting parents: a fixed parents[N] broke
    # silently when this module moved, leaving the layout engine without
    # d3-force-3d and every projection on the random fallback.
    start = (search_from or Path(__file__)).resolve()
    for ancestor in start.parents:
        frontend_node_modules = ancestor / "frontend" / "node_modules"
        if (frontend_node_modules / "d3-force-3d").exists():
            env[_D3_FORCE_NODE_MODULES_ENV] = str(frontend_node_modules)
            return


def node_force_available() -> bool:
    """True when this host can run the JS force engine at all."""

    if not (os.environ.get(_D3_FORCE_NODE_BINARY_ENV) or shutil.which("node")):
        return False
    env: dict[str, str] = dict(os.environ)
    _set_default_d3_node_modules(env)
    module_root = env.get(_D3_FORCE_NODE_MODULES_ENV)
    return bool(module_root) or _D3_FORCE_LAYOUT_SCRIPT.exists()


__all__ = [
    "_set_default_d3_node_modules",
    "node_force_available",
    "node_force_batch",
    "node_force_timeout_seconds",
]
