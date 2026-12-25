"""Process-local ingestion pipeline registry."""

from __future__ import annotations

from typing import Any

_pipeline: Any | None = None


class IngestionPipelineUnavailable(RuntimeError):
    """Raised when file ingestion is requested before startup wires a pipeline."""


def set_ingestion_pipeline(pipeline: Any | None) -> None:
    global _pipeline
    _pipeline = pipeline


def get_ingestion_pipeline() -> Any:
    if _pipeline is None:
        raise IngestionPipelineUnavailable("Ingestion pipeline not initialized")
    return _pipeline


__all__ = [
    "IngestionPipelineUnavailable",
    "get_ingestion_pipeline",
    "set_ingestion_pipeline",
]
