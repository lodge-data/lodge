"""Live page measurements for bounded relationship evidence cleanup."""

from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    StageTimings,
    add_stage_sample,
    record_nested_stage_timings,
    report_progress,
    start_stage,
)


class CleanupPageProgress:
    def __init__(
        self,
        timings: dict[str, float],
        callback: ProgressCallback | None,
        sink: dict[str, float] | None = None,
    ) -> None:
        self.timings = timings
        self.callback = callback
        self.scanned = (
            timings.item_counts.get("delete_relationship_outputs.scan_page", 0)
            if isinstance(timings, StageTimings)
            else 0
        )
        self.sink = sink
        # Publish before the first database page, which can itself be slow.
        report_progress(self.callback, "cleaning_relationship_evidence", self.scanned, None)
        self.started = start_stage()

    def __call__(self, scanned: int, evidence: int, relationships: int) -> None:
        add_stage_sample(
            self.timings,
            "delete_relationship_outputs.scan_page",
            self.started,
            items=scanned,
        )
        if isinstance(self.timings, StageTimings):
            for name, count in (
                ("cleanup_evidence_deleted", evidence),
                ("cleanup_relationships_deleted", relationships),
            ):
                self.timings.source_metrics[name] = self.timings.source_metrics.get(name, 0) + count
        self.scanned += scanned
        if self.sink is not None:
            record_nested_stage_timings(self.sink, "stale_cleanup", self.timings, accumulate=False)
            if isinstance(self.sink, StageTimings) and isinstance(self.timings, StageTimings):
                self.sink.source_metrics.update(self.timings.source_metrics)
        report_progress(self.callback, "cleaning_relationship_evidence", self.scanned, None)
        self.started = start_stage()
