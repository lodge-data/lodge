"""Prometheus metrics for tabular materialization stages.

Stage timings are exported from the durable run row by the database-backed
collector.  This module contains only process-local scratch-reclamation
counters; per-run labels are deliberately not emitted here because every API
replica would expose the same run and a Prometheus sum would double-count it.
"""

from __future__ import annotations

from prometheus_client import Counter

SCRATCH_RECLAMATION_SECONDS = Counter(
    "lodge_materialization_scratch_reclamation_seconds",
    "Wall-clock seconds spent reclaiming terminal or abandoned run scratch.",
)
SCRATCH_RECLAMATION_CPU_SECONDS = Counter(
    "lodge_materialization_scratch_reclamation_cpu_seconds",
    "Process CPU seconds spent reclaiming terminal or abandoned run scratch.",
)
SCRATCH_RECLAMATION_ROWS = Counter(
    "lodge_materialization_scratch_reclamation_rows",
    "Transient scratch rows reclaimed in bounded background pages.",
)
SCRATCH_RECLAMATION_CALLS = Counter(
    "lodge_materialization_scratch_reclamation_calls",
    "Bounded background scratch-reclamation passes.",
)
SCRATCH_ORPHAN_CLEANUP_CALLS = Counter(
    "lodge_materialization_join_target_orphan_cleanup_calls",
    "Worker-local sweeps for interrupted join-target scratch stores.",
)
SCRATCH_ORPHAN_CLEANUP_DIRECTORIES = Counter(
    "lodge_materialization_join_target_orphan_cleanup_directories",
    "Worker-local join-target scratch directories removed after their owner exited.",
)
SCRATCH_ORPHAN_CLEANUP_FAILURES = Counter(
    "lodge_materialization_join_target_orphan_cleanup_failures",
    "Worker-local join-target scratch cleanup failures tolerated during worker boot.",
)


__all__ = [
    "SCRATCH_RECLAMATION_CALLS",
    "SCRATCH_RECLAMATION_CPU_SECONDS",
    "SCRATCH_RECLAMATION_ROWS",
    "SCRATCH_RECLAMATION_SECONDS",
    "SCRATCH_ORPHAN_CLEANUP_CALLS",
    "SCRATCH_ORPHAN_CLEANUP_DIRECTORIES",
    "SCRATCH_ORPHAN_CLEANUP_FAILURES",
]
