"""Shared exceptions for connector stream runtime."""

from __future__ import annotations


class SyncCancelledError(Exception):
    """Raised from inside StreamReader when the operator cancelled the run.

    Caught by the worker (``process_connector_sync``), which records the
    job as ``status="cancelled"`` and exits cleanly without re-raising
    or re-classifying it as a failure.
    """

    def __init__(self, processed_so_far: int = 0) -> None:
        super().__init__("Sync cancelled by operator")
        self.processed_so_far = processed_so_far
