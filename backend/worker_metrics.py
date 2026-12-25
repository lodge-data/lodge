"""Dramatiq Prometheus configuration for local multi-worktree workers."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from dramatiq.middleware.prometheus import Prometheus


def configure_worker_prometheus(prometheus_module: Any) -> None:
    """Apply optional worker metrics overrides before Dramatiq forks metrics."""

    port = os.getenv("LODGE_DRAMATIQ_PROMETHEUS_PORT")
    if port:
        setattr(prometheus_module, "HTTP_PORT", int(port))

    worktree_key = os.getenv("LODGE_LOCAL_WORKTREE_KEY")
    if worktree_key:
        metrics_dir = Path(tempfile.gettempdir()) / f"dramatiq-prometheus-{worktree_key}"
        metrics_dir.mkdir(parents=True, exist_ok=True)
        setattr(prometheus_module, "DB_PATH", str(metrics_dir))


def serve_worker_metrics() -> int:
    """Start the exporter even when actor imports exceed Dramatiq's fork wait."""
    from dramatiq.middleware import prometheus

    configure_worker_prometheus(prometheus)
    return prometheus._run_exposition_server()  # type: ignore[no-any-return]


class ExplicitWorkerPrometheus(Prometheus):
    """Keep instrumentation while the supervisor starts the exporter explicitly."""

    @property
    def forks(self) -> list[Any]:
        return []
