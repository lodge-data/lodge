"""Strongly-typed aggregate of a connector sync run's outcome.

Replaces the inline `_SyncResultShim` class that `process_connector_sync`
used to synthesize before the `StreamReader` extraction. The worker now
returns a `SyncResult` instance from the extracted `StreamReader` and reads
its fields directly for job-row updates + entity-extraction dispatch.

The single-stream-per-source model has `SyncResult` carrying the
totals for a single stream. Multi-stream sources (Postgres
with one stream per table) use the `add_stream` method, which lets a
worker accumulate multiple `SyncResult`s into a single job-level total.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class SyncResult:
    """Counts + error state from reading one or more streams."""

    files_found: int = 0
    # True once the stream has listed everything it will read, so
    # ``files_found`` is its final total. Streams that read records as they go
    # (most API sources) never list first, so their total is known only at the end.
    listing_complete: bool = False
    processed: int = 0
    skipped: int = 0
    skipped_bytes: int = 0
    failed: int = 0
    per_category: dict[str, dict[str, int]] = field(default_factory=dict)
    skipped_bytes_by_category_reason: dict[str, dict[str, int]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    reconciliation: dict[str, int] = field(default_factory=dict)
    # Only text-document files produce chunks that need entity
    # extraction downstream; media/structured handlers create rows
    # but no chunks. The worker reads this list after the sync run
    # to scope the entity-extraction job to exactly what changed.
    processed_document_ids: list[uuid.UUID] = field(default_factory=list)
    # Internal-state streams that materialize into DataTables should advance
    # their cursor only after source.finalize_sync() commits the rows. The
    # reader records the terminal state here; the worker persists it after
    # successful finalization.
    pending_stream_states: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add_stream(self, other: "SyncResult") -> None:
        """Merge another stream's result into this total.

        Category counts are summed per-category; error messages and
        processed document ids are concatenated. The caller is
        responsible for ensuring the merge is semantically valid
        (e.g. don't merge results from unrelated projects).
        """
        self.files_found += other.files_found
        self.processed += other.processed
        self.skipped += other.skipped
        self.skipped_bytes += other.skipped_bytes
        self.failed += other.failed
        for cat, counts in other.per_category.items():
            existing = self.per_category.setdefault(
                cat, {"processed": 0, "skipped": 0, "failed": 0}
            )
            for key in ("processed", "skipped", "failed"):
                existing[key] += counts.get(key, 0)
        for cat, reasons in other.skipped_bytes_by_category_reason.items():
            existing_reasons = self.skipped_bytes_by_category_reason.setdefault(cat, {})
            for reason, byte_count in reasons.items():
                existing_reasons[reason] = existing_reasons.get(reason, 0) + byte_count
        self.errors.extend(other.errors)
        self.processed_document_ids.extend(other.processed_document_ids)
        self.pending_stream_states.update(other.pending_stream_states)
        for key, value in other.reconciliation.items():
            self.reconciliation[key] = self.reconciliation.get(key, 0) + value

    def metrics_dict(self) -> dict[str, Any]:
        """Shape expected by `PipelineOps.update_metrics`."""
        return {
            "files_found": self.files_found,
            "files_processed": self.processed,
            "files_skipped": self.skipped,
            "files_skipped_bytes": self.skipped_bytes,
            "files_failed": self.failed,
            "by_category": self.per_category,
            "skipped_bytes_by_category_reason": self.skipped_bytes_by_category_reason,
            "reconciliation": self.reconciliation,
        }
