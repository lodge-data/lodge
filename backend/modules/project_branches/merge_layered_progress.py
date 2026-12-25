"""Progress and per-statement stage timings of a layered merge.

The worker's progress callback attributes the time since its previous call to
the stage it names (``run_stage_timings``) and moves the run's progress clock
only when ``records`` passes what the run already published. A layered merge
therefore:

- publishes after every flip statement and every restore batch, under a stage
  naming the step and table (``layered_flip.replaced.ontology_property_values``),
  so a slow statement shows up by name in ``progress.stage_timings`` instead of
  in ``after_last_progress``;
- counts on from the run's published total, because readiness and the registry
  backfill publish first: a count that restarted at zero stayed below them and
  kept every later stage from moving the progress clock.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.project_branches.purge import ProgressCallback

StatementDone = Callable[[str, int], None]
"""Called after a statement or batch with its stage name and the rows it wrote."""


def ignore(stage: str, rows: int) -> None:
    """A ``StatementDone`` for callers that publish nothing."""


class LayeredProgress:
    """Monotonic records for one layered merge run, published per statement."""

    def __init__(self, publish: ProgressCallback, start: int = 0) -> None:
        self._publish = publish
        self.records = max(int(start), 0)

    def done(self, stage: str, rows: int = 0) -> None:
        """``stage`` finished and wrote ``rows`` rows."""

        self.records += max(int(rows), 0)
        if self._publish is not None:
            self._publish(f"layered_{stage}", 0, 0, self.records)

    def phase(self) -> ProgressCallback:
        """A callback for a phase that counts its own records from zero."""

        publish = self._publish
        if publish is None:
            return None
        start = self.records

        def forward(stage: str, completed: int, total: int, records: int) -> None:
            self.records = max(self.records, start + records)
            publish(stage, completed, total, self.records)

        return forward


def rowcount(result: object) -> int:
    return max(int(getattr(result, "rowcount", 0) or 0), 0)


def run_batches(
    session: Session,
    sql: str,
    params: dict[str, object],
    limit: int,
    done: Callable[[int], None] = lambda _rows: None,
) -> int:
    """Run ``sql`` (bounded by ``:limit``) until it writes nothing; returns the rows written."""

    total = 0
    while rows := rowcount(session.execute(text(sql), {**params, "limit": limit})):
        done(rows)
        total += rows
    return total


__all__ = ["LayeredProgress", "StatementDone", "ignore", "rowcount", "run_batches"]
