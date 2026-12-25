"""Engine-selection contracts for the network graph projection layout.

Which solver runs, what happens when it cannot, and what the run report and the
layout signature must say about it. The physics itself is contracted in
``test_network_graph_projection_layout.py``; this module is about the seam
between the pinned Node ``d3-force-3d`` engine and the numpy approximation
behind it, which is where a layout degrades silently if nobody is watching.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

import backend.core.network.projections.layout.force as projection_force
import backend.core.network.projections.layout.force_node as projection_force_node
import backend.core.network.projections.layout.multilevel.components as layout_components
from backend.core.network.projections.contracts import (
    _D3_FORCE_NODE_DEADLINE_FLOOR_SECONDS,
    _D3_FORCE_NODE_MIN_TIMEOUT_SECONDS,
    _D3_FORCE_NODE_SECONDS_PER_MILLION_NODE_TICKS,
    _PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT,
    NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
    NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
)
from backend.core.network.projections.layout.force_node import (
    node_force_available,
    node_force_timeout_seconds,
)
from backend.core.network.projections.layout.force_payload import (
    ForceGraph,
    ForcePayloadError,
    decode_force_response,
    encode_force_request,
)
from backend.core.network.projections.layout.force_python import PythonForceUnavailable
from backend.core.network.projections.layout.multilevel.components import GraphLayoutStats
from backend.core.network.projections.layout.signature import layout_signature
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadline,
    GraphExecutionDeadlineExceeded,
)

pytestmark = pytest.mark.unit


def test_packed_link_force_matches_the_pinned_node_engine() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    env = os.environ.copy()
    projection_force_node._set_default_d3_node_modules(env)
    subprocess.run(
        [node, "--test", str(Path(__file__).with_name("packed_link_force.test.mjs"))],
        env=env,
        check=True,
        capture_output=True,
        timeout=60,
    )


def test_node_layout_launch_leaves_memory_for_the_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert "--max-old-space-size=768" in args
        assert kwargs["timeout"] == 120.0
        # A failed child must remain an explicit engine failure, not a layout.
        return subprocess.CompletedProcess(args, 1, stdout=b"", stderr=b"heap exhausted")

    monkeypatch.setenv("LODGE_D3_FORCE_NODE_BINARY", "node")
    monkeypatch.setattr(projection_force_node.subprocess, "run", run)
    graph = ForceGraph(seeds=np.zeros((2, 2)), links=np.array([[0, 1]]), iterations=1)
    assert projection_force_node.node_force_batch([graph]) is None


def _chain(node_count: int, offset: int = 0) -> np.ndarray:
    return np.stack(
        [
            np.arange(offset, offset + node_count - 1),
            np.arange(offset + 1, offset + node_count),
        ],
        axis=1,
    ).astype(np.int32)


def _grid(side: int) -> tuple[int, np.ndarray]:
    """A ``side x side`` lattice: enough structure for physics to be visible."""

    index = np.arange(side * side).reshape(side, side)
    right = np.stack([index[:, :-1].ravel(), index[:, 1:].ravel()], axis=1)
    down = np.stack([index[:-1, :].ravel(), index[1:, :].ravel()], axis=1)
    return side * side, np.concatenate([right, down], axis=0).astype(np.int32)


def test_force_payload_round_trips_graphs_in_order() -> None:
    graphs = [
        ForceGraph(
            seeds=np.array([[1.0, 2.0], [3.0, 4.0]]),
            links=np.array([[0, 1]], dtype=np.int32),
            iterations=3,
        ),
        ForceGraph(
            seeds=np.array([[5.0, 6.0]]),
            links=np.zeros((0, 2), dtype=np.int32),
            iterations=0,
        ),
    ]
    request = encode_force_request(graphs)
    response = b"LDGP" + request[4:16] + np.array([[9.0, 8.0], [7.0, 6.0], [5.0, 4.0]]).tobytes()

    decoded = decode_force_response(response, graphs)

    assert [block.shape for block in decoded] == [(2, 2), (1, 2)]
    assert decoded[1].tolist() == [[5.0, 4.0]]
    assert len(request) == 16 + 2 * 48 + (2 * 16 + 1 * 8) + (1 * 16 + 0)


def test_force_payload_rejects_a_truncated_response() -> None:
    graphs = [
        ForceGraph(
            seeds=np.zeros((2, 2)),
            links=np.array([[0, 1]], dtype=np.int32),
            iterations=1,
        )
    ]

    with pytest.raises(ForcePayloadError):
        decode_force_response(b"LDGP" + b"\x00" * 12, graphs)


def test_layout_runs_the_pinned_node_engine_when_it_is_available() -> None:
    """The physics must come from d3-force-3d, not the numpy approximation."""

    node_count, links = _grid(10)
    calls: list[int] = []
    original = projection_force.node_force_batch

    def counting(graphs: list[ForceGraph]) -> list[np.ndarray] | None:
        result = original(graphs)
        calls.append(0 if result is None else len(graphs))
        return result

    projection_force.node_force_batch = counting  # type: ignore[assignment]
    try:
        layout_components.layout_graph_positions(node_count, links)
    finally:
        projection_force.node_force_batch = original  # type: ignore[assignment]

    if calls == [0]:
        pytest.skip("node/d3-force-3d is not installed in this environment")
    assert calls and all(call > 0 for call in calls)


def test_layout_falls_back_to_the_python_engine_without_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(projection_force, "node_force_batch", lambda graphs: None)
    node_count, links = _grid(8)

    positions = layout_components.layout_graph_positions(node_count, links)

    assert positions.shape == (node_count, 2)
    assert np.all(np.isfinite(positions))


def test_a_large_graph_without_node_fails_loudly_instead_of_degrading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No physics-free placement hides behind the engines.

    The Python approximation is O(n^2) and honest about it. Above its cap the
    run has to fail where an operator can see it; quietly scattering a million
    nodes on a spiral and calling it a layout is what this module replaced.
    """

    monkeypatch.setattr(projection_force, "node_force_batch", lambda graphs: None)
    node_count, links = _grid(60)
    assert node_count > _PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT

    with pytest.raises(PythonForceUnavailable):
        layout_components.layout_graph_positions(node_count, links)


def test_the_node_timeout_scales_with_the_work_it_was_handed() -> None:
    """A fixed 120 s cap cannot cover a 900k-node refinement level."""

    small = ForceGraph(
        seeds=np.zeros((40, 2)), links=np.zeros((0, 2), dtype=np.int32), iterations=120
    )
    large = ForceGraph(
        seeds=np.zeros((900_000, 2)), links=np.zeros((0, 2), dtype=np.int32), iterations=20
    )

    assert node_force_timeout_seconds([small]) == _D3_FORCE_NODE_MIN_TIMEOUT_SECONDS
    assert node_force_timeout_seconds([large]) > _D3_FORCE_NODE_MIN_TIMEOUT_SECONDS
    # 900k nodes x 20 ticks is 18M node-ticks, so the estimate is the rate x 18.
    assert node_force_timeout_seconds([large]) == pytest.approx(
        _D3_FORCE_NODE_SECONDS_PER_MILLION_NODE_TICKS * 18.0
    )


def test_the_node_timeout_never_outlives_the_graph_execution_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run budget, not the estimate, is the ceiling."""

    graph = ForceGraph(
        seeds=np.zeros((900_000, 2)), links=np.zeros((0, 2), dtype=np.int32), iterations=400
    )
    monkeypatch.setattr(
        projection_force_node,
        "active_graph_deadline",
        lambda: GraphExecutionDeadline.from_now(60.0),
    )

    assert node_force_timeout_seconds([graph]) <= 60.0


def test_an_exhausted_deadline_raises_instead_of_running_a_doomed_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A spent budget is not a one-second Node run followed by a fallback.

    The clamp used to floor the Node timeout at one second. That run always
    timed out, a timeout is indistinguishable from "no Node engine here", and
    the batch then went to the O(n^2) Python solver -- starting its work after
    the deadline it was meant to respect had already passed.
    """

    graph = ForceGraph(
        seeds=np.zeros((1_000, 2)), links=np.zeros((0, 2), dtype=np.int32), iterations=100
    )
    monkeypatch.setattr(
        projection_force_node,
        "active_graph_deadline",
        lambda: GraphExecutionDeadline(expires_at=0.0, wall_expires_at=0.0),
    )

    with pytest.raises(GraphExecutionDeadlineExceeded):
        node_force_timeout_seconds([graph])

    monkeypatch.setattr(
        projection_force_node,
        "active_graph_deadline",
        lambda: GraphExecutionDeadline.from_now(_D3_FORCE_NODE_DEADLINE_FLOOR_SECONDS + 30.0),
    )
    assert node_force_timeout_seconds([graph]) > 0.0


def test_an_exhausted_deadline_never_reaches_the_python_solver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole layout fails on a spent budget rather than degrading into numpy."""

    if not node_force_available():
        pytest.skip("node/d3-force-3d is not installed in this environment")

    def unreachable(graphs: list[ForceGraph]) -> list[np.ndarray]:
        raise AssertionError("an exhausted deadline must not start the Python solver")

    monkeypatch.setattr(
        projection_force_node,
        "active_graph_deadline",
        lambda: GraphExecutionDeadline(expires_at=0.0, wall_expires_at=0.0),
    )
    monkeypatch.setattr(projection_force, "python_force_batch", unreachable)
    node_count, links = _grid(6)

    with pytest.raises(GraphExecutionDeadlineExceeded):
        layout_components.layout_graph_positions(node_count, links)


def test_the_python_fallback_is_capped_on_the_batch_total_not_its_largest_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sixty graphs under the cap are sixty dense solves, not one small one."""

    monkeypatch.setattr(projection_force, "node_force_batch", lambda graphs: None)
    graphs = [
        ForceGraph(
            seeds=np.zeros((1_500, 2)), links=np.zeros((0, 2), dtype=np.int32), iterations=10
        )
        for _ in range(2)
    ]
    assert all(graph.node_count <= _PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT for graph in graphs)

    with pytest.raises(PythonForceUnavailable):
        projection_force.run_force_batch(graphs)


def test_a_small_component_batch_over_the_cap_fails_instead_of_slipping_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Small-component batches are built from graphs each well under the cap."""

    monkeypatch.setattr(projection_force, "node_force_batch", lambda graphs: None)
    links = np.concatenate([_chain(40, offset=index * 40) for index in range(60)], axis=0)
    assert 40 < _PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT < 2_400

    with pytest.raises(PythonForceUnavailable):
        layout_components.layout_graph_positions(2_400, links)


def test_a_genuinely_small_graph_still_runs_on_a_host_without_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cap refuses oversized work, not the Python engine itself."""

    monkeypatch.setattr(projection_force, "node_force_batch", lambda graphs: None)
    node_count, links = _grid(8)
    stats = GraphLayoutStats()

    positions = layout_components.layout_graph_positions(node_count, links, stats=stats)

    assert np.all(np.isfinite(positions))
    assert stats.engines == [NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE]


def test_the_layout_signature_pins_the_engine_that_produced_the_coordinates() -> None:
    """Otherwise a fallback layout keeps approximation coordinates forever.

    The topology never changes again, so the skip never lapses and the project
    is stranded on the numpy approximation while its neighbours get real
    physics. The engine identity is what makes that output stale.
    """

    digest = "0" * 64
    by_node = layout_signature(digest, engine=NETWORK_GRAPH_LAYOUT_NODE_ENGINE)
    by_python = layout_signature(digest, engine=NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE)

    assert by_node != by_python
    assert layout_signature(digest, engine=NETWORK_GRAPH_LAYOUT_NODE_ENGINE) == by_node
    assert layout_signature("1" * 64, engine=NETWORK_GRAPH_LAYOUT_NODE_ENGINE) != by_node


def test_the_run_report_names_the_engine_and_proves_the_physics_ran() -> None:
    """Duration alone looks the same as a placement that skipped the physics."""

    node_count, links = _grid(10)
    stats = GraphLayoutStats()

    layout_components.layout_graph_positions(node_count, links, stats=stats)

    assert stats.engines in (
        [NETWORK_GRAPH_LAYOUT_NODE_ENGINE],
        [NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE],
    )
    assert stats.levels
    for level in stats.levels:
        assert level.nodes > 0
        assert level.iterations > 0
        assert level.engine == stats.engines[0]
        assert level.describe().endswith("s")
