"""
Pipeline operations runner: context manager that wraps checkpoint/audit/metrics.

Keeps pipeline integration to 2-3 lines instead of 30+. Handles PipelineRun
lifecycle (create or resume, mark complete/failed on exit).

Supports cooperative cancellation via Redis flag:
  lodge:cancel:{run_id} -> "1"
The cancel check runs on every call to checkpoint(). When set, PipelineOps
raises PipelineCancelled which __exit__ catches and marks the run as
"cancelled" (a new terminal state, resumable).
"""

import logging
import uuid
from typing import Optional

from backend.core.ontology.branch_preflight import branch_writes_permitted
from backend.core.ops.audit import log_decision
from backend.core.ops.checkpoint import (
    checkpoint as save_checkpoint,
)
from backend.core.ops.checkpoint import (
    complete_run,
    get_or_create_run,
    get_resume_index,
    log_error,
    update_metrics,
    update_progress,
)
from backend.models.pipelines.pipeline_runs import PipelineRun

logger = logging.getLogger(__name__)


class PipelineCancelled(Exception):
    """Raised when a pipeline run is cancelled via Redis cancel flag."""


def _cancel_key(run_id: uuid.UUID) -> str:
    return f"lodge:cancel:{run_id}"


class PipelineOps:
    """Context manager for pipeline run lifecycle + observability.

    Usage:
        with PipelineOps(session_factory, project_id, "document_ingestion", total_items=10) as ops:
            for idx, item in enumerate(items):
                if idx < ops.start_index:
                    continue
                try:
                    process(item)
                    ops.log_decision(str(item.id), "processed", reasoning="...")
                except Exception as exc:
                    ops.log_error(str(item.id), str(exc))
                ops.checkpoint(idx + 1)  # also checks cancel flag -- may raise
                ops.update_progress(processed=idx + 1)
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        pipeline_type: str,
        total_items: int,
        job_id: uuid.UUID | None = None,
        resume_key: str | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._pipeline_type = pipeline_type
        self._total_items = total_items
        self._job_id = job_id
        self._resume_key = resume_key
        self.run_id: Optional[uuid.UUID] = None
        self.start_index: int = 0
        self._last_failed: int = 0
        self._last_processed: int = 0

    def __enter__(self) -> "PipelineOps":
        # ``pipeline_runs`` is legacy Main-only bookkeeping with no
        # project_branch_id column, so creating this row inside a checked-out
        # branch is rejected by the branch write guard. That rejection is
        # permanent, but it surfaced as a "transient" connector failure and
        # retried forever: a connector sync in a branch fetched every file
        # successfully and then stalled, five nodes at a time, with no way for
        # the operator or the agent to see why.
        #
        # The durable state for this work is the branch-scoped ingestion job,
        # not this row, so in branch scope the legacy record is skipped. The
        # cost is resume-from-checkpoint and the Redis cancel flag, both of
        # which key off ``run_id``; a branch sync therefore runs unresumable
        # rather than not at all. Migrating the table gets resume back.
        if not branch_writes_permitted(("pipeline_runs",)):
            logger.info(
                "Skipping legacy pipeline_run for %s: branch-scoped work is "
                "tracked by its ingestion job",
                self._pipeline_type,
            )
            return self
        with self._session_factory() as session:
            run = get_or_create_run(
                session,
                self._project_id,
                self._pipeline_type,
                self._total_items,
                job_id=self._job_id,
                resume_key=self._resume_key,
            )
            self.run_id = run.id
            self.start_index = get_resume_index(run)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self.run_id is None:
            return False
        with self._session_factory() as session:
            run = session.get(PipelineRun, self.run_id)
            if run is None:
                return False

            if isinstance(exc, PipelineCancelled):
                logger.info("Pipeline %s cancelled by user", self._pipeline_type)
                complete_run(session, run, status="cancelled")
                # Clear the cancel flag so a subsequent resume isn't
                # immediately re-cancelled.
                try:
                    from backend.core.clients.redis import get_redis

                    get_redis().delete(_cancel_key(self.run_id))
                except Exception:
                    logger.debug("Failed to clear cancel flag for %s", self.run_id)
                # Swallow PipelineCancelled so dramatiq doesn't mark the
                # actor as failed (cancellation is not a failure).
                return True

            if exc is not None:
                logger.exception("Pipeline %s failed", self._pipeline_type)
                complete_run(session, run, status="failed")
                return False

            if self._last_failed > 0 and self._last_processed == 0:
                complete_run(session, run, status="failed")
            elif self._last_failed > 0:
                complete_run(session, run, status="partial")
            else:
                complete_run(session, run, status="complete")
        return False

    def _check_cancelled(self) -> bool:
        if self.run_id is None:
            return False
        try:
            from backend.core.clients.redis import get_redis

            return bool(get_redis().exists(_cancel_key(self.run_id)))
        except Exception:
            logger.debug("Failed to read cancel flag for %s", self.run_id)
            return False

    def checkpoint(self, next_index: int, extra: dict | None = None) -> None:
        if self.run_id is None:
            return
        if self._check_cancelled():
            raise PipelineCancelled(f"Run {self.run_id} cancelled")
        with self._session_factory() as session:
            run = session.get(PipelineRun, self.run_id)
            if run is not None:
                save_checkpoint(session, run, next_index, extra=extra)

    def update_progress(self, processed: int = 0, skipped: int = 0, failed: int = 0) -> None:
        self._last_processed = processed
        self._last_failed = failed
        if self.run_id is None:
            return
        with self._session_factory() as session:
            run = session.get(PipelineRun, self.run_id)
            if run is not None:
                update_progress(session, run, processed=processed, skipped=skipped, failed=failed)

    def update_metrics(self, metrics: dict) -> None:
        if self.run_id is None:
            return
        with self._session_factory() as session:
            run = session.get(PipelineRun, self.run_id)
            if run is not None:
                update_metrics(session, run, metrics)

    def log_error(self, item_id: str, error: str) -> None:
        if self.run_id is None:
            return
        with self._session_factory() as session:
            run = session.get(PipelineRun, self.run_id)
            if run is not None:
                log_error(session, run, item_id, error)

    def log_decision(
        self,
        item_id: str,
        action: str,
        details: dict | None = None,
        reasoning: str = "",
    ) -> None:
        if self.run_id is None:
            return
        with self._session_factory() as session:
            log_decision(
                session,
                self.run_id,
                item_id,
                action,
                details=details,
                reasoning=reasoning,
            )
            session.commit()
