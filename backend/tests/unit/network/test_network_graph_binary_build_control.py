import pytest

from backend.core.network.projections.binary.build_control import (
    BinaryArtifactCancelled,
    BinaryBuildControl,
    binary_build_control,
    checkpoint,
    inline_binary_work_fits,
)


def test_binary_build_control_forwards_bounded_progress() -> None:
    seen: list[tuple[str, int, int | None]] = []
    with binary_build_control(
        BinaryBuildControl(
            progress=lambda stage, processed, total: seen.append((stage, processed, total)),
            cancel=lambda: False,
        )
    ):
        checkpoint("pack_nodes", 1024, 4096)

    assert seen == [("pack_nodes", 1024, 4096)]


def test_binary_build_control_stops_at_cancel_checkpoint() -> None:
    with binary_build_control(BinaryBuildControl(progress=lambda *_: None, cancel=lambda: True)):
        with pytest.raises(BinaryArtifactCancelled):
            checkpoint("pack_edges", 1, 2)


@pytest.mark.parametrize(
    "nodes,edges,expected",
    [
        (256, 2048, True),
        (257, 0, False),
        (2, 2049, False),
    ],
)
def test_inline_binary_work_bounds_both_population_dimensions(nodes, edges, expected):
    from types import SimpleNamespace

    assert inline_binary_work_fits(SimpleNamespace(node_count=nodes, edge_count=edges)) is expected
