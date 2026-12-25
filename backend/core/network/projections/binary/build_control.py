"""Cooperative control hooks for worker-side binary artifact packing."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled


class BinaryArtifactCancelled(RuntimeError, GraphExecutionCancelled):
    """Raised at a bounded packing checkpoint after an operator cancels."""


ProgressCallback = Callable[..., None]


@dataclass(frozen=True)
class BinaryBuildControl:
    progress: ProgressCallback
    cancel: Callable[[], bool]
    cancel_fresh: Callable[[], bool] | None = None

    def checkpoint(
        self,
        stage: str,
        processed: int,
        total: int | None,
        *,
        force_cancel: bool = False,
    ) -> None:
        self.progress(stage, processed, total)
        cancel = self.cancel_fresh if force_cancel and self.cancel_fresh else self.cancel
        if cancel():
            raise BinaryArtifactCancelled("network graph artifact packing cancelled")


_CONTROL: ContextVar[BinaryBuildControl | None] = ContextVar(
    "network_graph_binary_build_control",
    default=None,
)


@contextmanager
def binary_build_control(control: BinaryBuildControl) -> Iterator[None]:
    token = _CONTROL.set(control)
    try:
        yield
    finally:
        _CONTROL.reset(token)


def checkpoint(
    stage: str,
    processed: int,
    total: int | None,
    *,
    force_cancel: bool = False,
) -> None:
    control = _CONTROL.get()
    if control is not None:
        control.checkpoint(stage, processed, total, force_cancel=force_cancel)


def inline_binary_work_fits(projection) -> bool:
    """Bound all HTTP-side packing, counting and topology by both dimensions."""
    from backend.core.network.projections.viewer_requests import INLINE_EDGES, INLINE_NODES

    return projection.node_count <= INLINE_NODES and projection.edge_count <= INLINE_EDGES


__all__ = [
    "BinaryArtifactCancelled",
    "BinaryBuildControl",
    "binary_build_control",
    "checkpoint",
    "inline_binary_work_fits",
]
