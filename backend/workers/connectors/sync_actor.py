"""Connector sync actor orchestration for the ingestion worker."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any, Optional

from dramatiq.middleware.shutdown import Shutdown
from dramatiq.middleware.time_limit import TimeLimitExceeded

from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.sources import Source
from backend.modules.library.destinations import connector_destination

logger = logging.getLogger(__name__)

#: Sources ask whether to stop before every request and record; the answer
#: costs a database session and a credential check (~13 ms), and asking on the
#: event loop stalls every concurrent request. One lookup a second is plenty.
CONNECTOR_CANCEL_POLL_SECONDS = 1.0


def reconcile_source_progress(
    *,
    source: Any,
    job_id: uuid.UUID,
    prior_counts: tuple[int, int, int, int],
    update_job: Callable[..., None],
) -> tuple[int, int, int, int]:
    """Reconcile job counters to the source's last durable resume boundary."""

    reconcile = getattr(source, "reconcile_replayed_progress", None)
    if callable(reconcile):
        reconciled_counts = tuple(reconcile(prior_counts))
    elif getattr(source, "RESTARTS_FROM_BEGINNING", False) and any(prior_counts):
        reconciled_counts = (0, 0, 0, 0)
    else:
        reconciled_counts = prior_counts
    if reconciled_counts == prior_counts:
        return prior_counts
    processed, skipped, failed, total = reconciled_counts
    update_job(
        job_id,
        total_files=total,
        processed_files=processed,
        skipped_files=skipped,
        failed_files=failed,
    )
    return reconciled_counts


def run_connector_sync_actor(
    *,
    job_id: str,
    connector_id: str,
    retry_token: str | None,
    refresh_settings: Callable[[], None],
    get_session: Callable[[], Any],
    get_pipeline: Callable[[], Any],
    get_loop: Callable[[], Any],
    update_job: Callable[..., None],
    job_result_details: Callable[[uuid.UUID], dict],
    job_progress_counts: Callable[[uuid.UUID], dict[str, int]],
    update_pipeline_connector_progress: Callable[..., None],
    pipeline_source_progress_reporter: Callable[..., Any],
    announce_documents_ingested: Callable[..., None],
    release_dispatch_lock: Callable[..., None],
    advance_pipeline_for_connector_job: Callable[..., None],
    connector_error_from_sync_result: Callable[..., Any],
    enqueue_retry: Callable[[Any, float], None],
    connector_job_retry_delay_seconds: Callable[..., float],
    transient_failure_escalation_threshold: int,
    listing_progress_update_every_files: int,
    listing_progress_update_min_seconds: float,
    pipeline_node_progress_update_min_seconds: float,
) -> None:
    """Run one connector sync actor invocation."""

    from backend.core.jobs.cancel_flag import (
        clear_cancel_flag,
        is_cancel_requested,
    )

    jid = uuid.UUID(job_id)
    cid = uuid.UUID(connector_id)
    refresh_settings()

    source: Optional[Source] = None
    connector_type = "unknown"
    sync_started_at = time.perf_counter()
    dispatch_lock_released = False
    keep_dispatch_lock_for_retry = False
    dispatch_context: dict | None = None

    def _release_dispatch_lock_now() -> None:
        nonlocal dispatch_lock_released
        if dispatch_lock_released:
            return
        try:
            release_dispatch_lock(cid, owner_job_id=jid)
            dispatch_lock_released = True
        except Exception:
            logger.exception("Failed to release dispatch lock for %s", cid)

    placement = ExitStack()
    try:
        from backend.workers.connectors.sync_setup import load_connector_sync_setup

        setup = load_connector_sync_setup(
            job_id=jid,
            connector_id=cid,
            sync_started_at=sync_started_at,
            get_session=get_session,
            update_job=update_job,
            release_dispatch_lock_now=_release_dispatch_lock_now,
            retry_token=retry_token,
        )
        connector_type = setup.connector_type
        if setup.should_return:
            keep_dispatch_lock_for_retry = setup.preserve_dispatch_lock
            return

        project_id = setup.project_id
        connector_snapshot = setup.connector_snapshot
        assert project_id is not None
        assert connector_snapshot is not None
        credentials = setup.credentials
        connector_config_json = setup.connector_config_json
        started_by = setup.started_by
        prior_processed_files = setup.prior_processed_files
        prior_skipped_files = setup.prior_skipped_files
        prior_failed_files = setup.prior_failed_files
        prior_total_files = setup.prior_total_files
        dispatch_context = setup.dispatch_context
        cumulative_processed_document_ids = setup.cumulative_processed_document_ids
        placement.enter_context(connector_destination(get_session, project_id, dispatch_context))

        from backend.workers.connectors.sync_source import start_connector_sync_source

        source_start = start_connector_sync_source(
            job_id=jid,
            connector_snapshot=connector_snapshot,
            credentials=credentials,
            connector_config_json=connector_config_json,
            dispatch_context=dispatch_context,
            get_session=get_session,
            get_pipeline=get_pipeline,
            get_loop=get_loop,
            update_job=update_job,
            update_pipeline_connector_progress=update_pipeline_connector_progress,
            pipeline_source_progress_reporter=pipeline_source_progress_reporter,
        )
        source = source_start.source
        streams = source_start.streams
        pipeline = source_start.pipeline
        loop = source_start.loop

        (
            prior_processed_files,
            prior_skipped_files,
            prior_failed_files,
            prior_total_files,
        ) = reconcile_source_progress(
            source=source,
            job_id=jid,
            prior_counts=(
                prior_processed_files,
                prior_skipped_files,
                prior_failed_files,
                prior_total_files,
            ),
            update_job=update_job,
        )

        def _should_cancel() -> bool:
            if is_cancel_requested(jid):
                return True
            if connector_snapshot.account_id is not None:
                from backend.core.connectors.security.accounts import load_connector_credentials
                from backend.models.connectors.configs import ConnectorConfig

                with get_session() as access_session:
                    current = access_session.get(ConnectorConfig, cid)
                    if current is None:
                        return True
                    load_connector_credentials(
                        access_session,
                        current,
                        actor_id=started_by,
                        background=bool(credentials.get("__lodge_background")),
                        config=connector_config_json,
                    )
            return False

        from backend.core.jobs.cancel_poll import CancelPoll
        from backend.workers.connectors.sync_runner import run_connector_sync_streams

        run_result = run_connector_sync_streams(
            source=source,
            connector_snapshot=connector_snapshot,
            streams=streams,
            pipeline=pipeline,
            loop=loop,
            session_factory=get_session,
            project_id=project_id,
            job_id=jid,
            connector_id=cid,
            started_by=started_by,
            dispatch_context=dispatch_context,
            reprocess=setup.reprocess,
            cumulative_processed_document_ids=cumulative_processed_document_ids,
            prior_processed_files=prior_processed_files,
            prior_skipped_files=prior_skipped_files,
            prior_failed_files=prior_failed_files,
            prior_total_files=prior_total_files,
            should_cancel=CancelPoll(_should_cancel, interval=CONNECTOR_CANCEL_POLL_SECONDS),
            update_job=update_job,
            update_pipeline_connector_progress=update_pipeline_connector_progress,
            announce_documents_ingested=announce_documents_ingested,
            listing_progress_update_every_files=listing_progress_update_every_files,
            listing_progress_update_min_seconds=listing_progress_update_min_seconds,
            pipeline_node_progress_update_min_seconds=(pipeline_node_progress_update_min_seconds),
        )
        sync_result = run_result.sync_result
        result_details = run_result.result_details
        cumulative_processed_document_ids = run_result.cumulative_processed_document_ids

        from backend.workers.connectors.sync_completion import complete_connector_sync

        complete_connector_sync(
            job_id=jid,
            connector_id=cid,
            connector_type=connector_type,
            started_at=sync_started_at,
            sync_result=sync_result,
            result_details=result_details,
            prior_result_details=job_result_details(jid),
            cumulative_processed_document_ids=cumulative_processed_document_ids,
            prior_document_count=run_result.prior_document_count,
            prior_processed_files=prior_processed_files,
            prior_skipped_files=prior_skipped_files,
            prior_failed_files=prior_failed_files,
            prior_total_files=prior_total_files,
            transient_failure_escalation_threshold=transient_failure_escalation_threshold,
            get_session=get_session,
            update_job=update_job,
            release_dispatch_lock_now=_release_dispatch_lock_now,
            advance_pipeline_for_connector_job=advance_pipeline_for_connector_job,
            connector_error_from_sync_result=connector_error_from_sync_result,
        )

    except SyncCancelledError as exc:
        from backend.workers.connectors.sync_cancellation import (
            handle_connector_sync_cancellation,
        )

        handle_connector_sync_cancellation(
            job_id=jid,
            connector_id=cid,
            processed_so_far=exc.processed_so_far,
            job_result_details=job_result_details,
            update_job=update_job,
            release_dispatch_lock_now=_release_dispatch_lock_now,
            advance_pipeline_for_connector_job=advance_pipeline_for_connector_job,
            clear_cancel_flag=clear_cancel_flag,
        )
    except (Exception, TimeLimitExceeded, Shutdown) as exc:
        from backend.workers.connectors.sync_failure import handle_connector_sync_failure

        # ``TimeLimitExceeded`` and ``Shutdown`` subclass ``Interrupt``
        # (a BaseException), so a bare ``except Exception`` never saw them.
        # Both map to a transient ``TimeoutError`` so the failure handler
        # enqueues a delayed retry of the SAME job, which resumes from
        # durable checkpoints on the next (or the freshly deployed) worker.
        failure: Exception
        if isinstance(exc, TimeLimitExceeded):
            failure = TimeoutError(
                "Connector sync exceeded the worker time limit; resuming from durable checkpoints"
            )
        elif isinstance(exc, Shutdown):
            failure = TimeoutError(
                "Connector sync interrupted by worker shutdown; resuming from durable checkpoints"
            )
        else:
            failure = exc

        failure_result = handle_connector_sync_failure(
            exc=failure,
            job_id=jid,
            connector_id=cid,
            source=source,
            connector_type=connector_type,
            sync_started_at=sync_started_at,
            transient_failure_escalation_threshold=transient_failure_escalation_threshold,
            get_session=get_session,
            update_job=update_job,
            job_result_details=job_result_details,
            job_progress_counts=job_progress_counts,
            update_pipeline_connector_progress=update_pipeline_connector_progress,
            release_dispatch_lock_now=_release_dispatch_lock_now,
            advance_pipeline_for_connector_job=advance_pipeline_for_connector_job,
            enqueue_retry=lambda args, delay: enqueue_retry(args, delay),
            connector_job_retry_delay_seconds=connector_job_retry_delay_seconds,
            counts_toward_escalation=not isinstance(exc, Shutdown),
        )
        keep_dispatch_lock_for_retry = failure_result.keep_dispatch_lock_for_retry
        if failure_result.should_return:
            return
    finally:
        placement.close()
        if not keep_dispatch_lock_for_retry:
            _release_dispatch_lock_now()
