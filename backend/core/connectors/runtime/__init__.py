"""Runtime helpers for connector sync execution.

`StreamReader` owns the per-stream read-dedup-dispatch loop that
was previously inlined in `backend/workers/ingest.py::process_connector_sync`.
`SyncResult` is the strongly-typed aggregate of counts and error
state that replaces the hand-rolled `_SyncResultShim` class the old
worker function used internally.

Both are deliberately independent of Dramatiq, FastAPI, and the
connector-specific models so tests can exercise them with fake
sources and fake handlers.
"""

from backend.core.connectors.runtime.stream_reader import (
    StreamReader,
    SyncCancelledError,
)
from backend.core.connectors.runtime.sync_result import SyncResult

__all__ = ["StreamReader", "SyncCancelledError", "SyncResult"]
