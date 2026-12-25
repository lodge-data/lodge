"""Shared transform execution errors."""

from __future__ import annotations

import uuid
from typing import Any, NamedTuple


class TransformExecutionError(Exception):
    """Raised when a transform executor cannot proceed safely."""


class TransformAccessRefreshing(TransformExecutionError):
    """Project access hides an asset this run needs until a refresh finishes.

    The asset is the output table, an input, or a lineage endpoint. It is not
    gone, so the run is not complete: everything it wrote rolls back with it. A
    caller that can wait (a pipeline step) holds and retries. Any other caller
    reports it, and a later run succeeds.
    """


class TransformResult(NamedTuple):
    """Return shape shared by transform executors."""

    output_datatable_id: uuid.UUID
    pg_table_name: str
    row_count: int
    columns: list[dict[str, Any]]


__all__ = ["TransformAccessRefreshing", "TransformExecutionError", "TransformResult"]
