"""
Dramatiq actors for document ingestion.

Each actor runs in the worker process (not the API server). The API stores
uploaded file bytes in Redis with a TTL and enqueues a lightweight message
containing only a reference key. The worker retrieves the bytes from Redis,
runs the pipeline, and updates the job row in Postgres.
"""

import logging
import uuid

import dramatiq

import backend.workers.runtime as _runtime
from backend.core.connectors.jobs.dispatch import TRANSIENT_FAILURE_ESCALATION_THRESHOLD
from backend.workers.connectors.progress import (
    advance_pipeline_for_connector_job,
    pipeline_source_progress_reporter,
    update_pipeline_connector_progress,
)
from backend.workers.connectors.retry import (
    connector_error_from_sync_result as _connector_error_from_sync_result,
)
from backend.workers.connectors.retry import (
    connector_job_retry_delay_seconds as _connector_job_retry_delay_seconds,
)
from backend.workers.documents.events import announce_documents_ingested

logger = logging.getLogger(__name__)

LISTING_PROGRESS_UPDATE_EVERY_FILES = 250
LISTING_PROGRESS_UPDATE_MIN_SECONDS = 1.0
PIPELINE_NODE_PROGRESS_UPDATE_MIN_SECONDS = 2.0


def _get_redis():
    return _runtime.get_redis()


def _refresh_settings() -> None:
    """Reload setting overrides from the DB so the worker picks up edits
    made via the admin panel without needing a restart."""
    _runtime.refresh_settings_overrides()


def _get_engine():
    return _runtime.get_engine()


def _get_session():
    return _runtime.get_session()


# Register the worker's control sessions with the token-usage background
# helper so LLM call sites anywhere in the ingestion path (embeddings,
# entity extraction, dedup agent, etc.) can meter their usage without a
# session threaded through every signature. Workers run in a separate
# dramatiq process from the api, so they do NOT hit main.py's lifespan
# — this module-level call is the only registration point for the
# worker context. Callers hold a work session, so see ``get_control_session``.
from backend.core.db.session import get_control_session  # noqa: E402
from backend.core.ops.token_usage import (  # noqa: E402
    configure_session_factory as _configure_usage_factory,
)

_configure_usage_factory(get_control_session)


def _get_loop():
    """Return the current thread's event loop, creating it on first use.

    Dramatiq runs each actor on a thread from a per-process pool. A
    process-wide singleton loop would crash with "event loop is already
    running" when two threads call `loop.run_until_complete` concurrently.
    Thread-local loops are isolated, so each actor invocation gets a clean
    loop without contention.
    """
    return _runtime.get_loop()


def _get_pipeline():
    # The pipeline is keyed to the thread's current loop so the
    # embedder's httpx client, the asyncpg pool, and the asyncio.Lock
    # inside PgVectorStore stay bound to the same loop that
    # `run_until_complete` is driving. If the thread-local loop was
    # closed and replaced (which `_get_loop` does on `is_closed()`),
    # rebuild the pipeline too -- the previous one's async resources
    # belong to a dead loop.
    return _runtime.get_pipeline(_get_session)


def _update_job(job_id: uuid.UUID, **kwargs) -> None:
    """Update job fields in the database."""
    _runtime.update_job(job_id, session_factory=_get_session, **kwargs)


def _job_result_details(job_id: uuid.UUID) -> dict:
    return _runtime.job_result_details(job_id, session_factory=_get_session)


def _job_progress_counts(job_id: uuid.UUID) -> dict[str, int]:
    return _runtime.job_progress_counts(job_id, session_factory=_get_session)


def _advance_pipeline_for_connector_job(
    *,
    connector_id: uuid.UUID,
    job_id: uuid.UUID,
    dispatch_context: dict | None,
) -> None:
    advance_pipeline_for_connector_job(
        connector_id=connector_id,
        job_id=job_id,
        dispatch_context=dispatch_context,
        session_factory=_get_session,
    )


def _update_pipeline_connector_progress(
    *,
    job_id: uuid.UUID,
    dispatch_context: dict | None,
    counts: dict,
    phase: str,
    phase_label: str,
    message: str | None = None,
    recent_errors: list[str] | None = None,
) -> None:
    update_pipeline_connector_progress(
        job_id=job_id,
        dispatch_context=dispatch_context,
        counts=counts,
        phase=phase,
        phase_label=phase_label,
        session_factory=_get_session,
        message=message,
        recent_errors=recent_errors,
    )


def _pipeline_source_progress_reporter(
    *,
    job_id: uuid.UUID,
    dispatch_context: dict | None,
):
    return pipeline_source_progress_reporter(
        job_id=job_id,
        dispatch_context=dispatch_context,
        session_factory=_get_session,
    )


def _announce_documents_ingested(
    project_id: uuid.UUID,
    started_by: uuid.UUID | None = None,
    document_ids: list[uuid.UUID] | None = None,
    *,
    ingestion_job_id: uuid.UUID | None = None,
    connector_id: uuid.UUID | None = None,
) -> None:
    """Compatibility wrapper for tests and historical worker call sites."""

    announce_documents_ingested(
        session_factory=_get_session,
        project_id=project_id,
        started_by=started_by,
        document_ids=document_ids,
        ingestion_job_id=ingestion_job_id,
        connector_id=connector_id,
    )


def _load_staging(staging_key: str) -> bytes:
    """Load file bytes from Redis staging and delete the key."""
    return _runtime.load_staging(staging_key, redis_factory=_get_redis)


@dramatiq.actor(queue_name="connectors", max_retries=0, time_limit=3_600_000)  # 1 hour max
def process_upload(
    job_id: str,
    staging_key: str,
    filename: str,
    mime_type: str,
    project_branch_id: str | None = None,
) -> None:
    """Process a single uploaded file asynchronously.

    File bytes are stored in Redis under staging_key by the API.
    project_id is read from the job row (not trusted from the message).
    """
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers.documents.upload_processing import run_document_upload

    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        run_document_upload(
            job_id,
            staging_key,
            filename,
            mime_type,
            refresh_settings=_refresh_settings,
            get_session=_get_session,
            load_staging=_load_staging,
            update_job=_update_job,
            get_pipeline=_get_pipeline,
            get_loop=_get_loop,
            announce_documents_ingested=_announce_documents_ingested,
        )


@dramatiq.actor(queue_name="connectors", max_retries=0, time_limit=3_600_000)  # 1 hour max
def process_datatable_upload(
    job_id: str,
    staging_key: str,
    display_name: str,
    filename: str,
    content_hash: str,
    append_to_table_id: str | None = None,
    project_branch_id: str | None = None,
    replace_table_id: str | None = None,
    library_destination: dict[str, str | None] | None = None,
) -> None:
    """Parse a staged CSV/Excel blob and materialize it as a DataTable.

    Replaces the synchronous `POST /tables/upload` path: the API now
    stages bytes in Redis and enqueues this actor, returning 202 with
    the job id so the UI can render a progress bar instead of blocking
    the request thread for the duration of a multi-million-row COPY.

    project_id and started_by are read from the IngestionJob row (not
    trusted from the message). content_hash is supplied by the API
    for the dedup short-circuit *and* re-verified here against the
    actual staged bytes — the persisted hash on the DataTable row
    must reflect what was COPYed, not what the API claimed at
    enqueue time. A mismatch means the staging blob was rewritten
    between enqueue and worker pickup; we fail the job rather than
    persist a hash that lies about the data.
    """
    from backend.core.middleware.library_context import (
        DeferredDestination,
        deferred_destination_scope,
    )
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers.documents.upload_processing import run_datatable_upload

    with (
        selected_branch_scope(resolve_project_branch_argument(project_branch_id)),
        deferred_destination_scope(DeferredDestination.from_payload(library_destination)),
    ):
        run_datatable_upload(
            job_id,
            staging_key,
            display_name,
            filename,
            content_hash,
            append_to_table_id,
            replace_table_id,
            refresh_settings=_refresh_settings,
            get_session=_get_session,
            load_staging=_load_staging,
            update_job=_update_job,
        )


@dramatiq.actor(queue_name="connectors", max_retries=0, time_limit=14_400_000)  # 4 hours max
def process_bulk_upload(
    job_id: str,
    file_keys: list[dict],
    use_batch: bool = False,
    project_branch_id: str | None = None,
) -> None:
    """Process multiple uploaded files asynchronously.

    file_keys: [{"staging_key": ..., "filename": ..., "mime_type": ...}]
    use_batch: if True, uses the OpenAI Batch API (50% cheaper, submit/poll/retrieve).
               if False, embeds inline per-file (faster for small batches).
    """
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers.documents.upload_processing import run_bulk_upload

    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        run_bulk_upload(
            job_id,
            file_keys,
            use_batch,
            refresh_settings=_refresh_settings,
            get_session=_get_session,
            load_staging=_load_staging,
            update_job=_update_job,
            get_pipeline=_get_pipeline,
            get_loop=_get_loop,
            announce_documents_ingested=_announce_documents_ingested,
        )


#: Wall-clock ceiling for one connector sync. Named so the pipeline stale-job
#: watchdog (``connector_lifecycle._connector_sync_stale_after``) derives its
#: threshold from the same number: a started sync silent well past this had its
#: worker die without finalising.
CONNECTOR_SYNC_TIME_LIMIT_MS = 14_400_000  # 4 hours


@dramatiq.actor(
    queue_name="connectors",
    max_retries=0,
    time_limit=CONNECTOR_SYNC_TIME_LIMIT_MS,
    # Raise ``Shutdown`` in this actor's thread when the worker process is
    # asked to stop (every deploy restarts the worker). Without it a sync
    # spanning a deploy dies with SIGKILL after the grace period and its
    # IngestionJob stays ``running`` forever with no error.
    notify_shutdown=True,
)
def process_connector_sync(
    job_id: str,
    connector_id: str,
    project_branch_id: str | None = None,
    retry_token: str | None = None,
) -> None:
    """Sync files from a connector (e.g. Google Drive) through the pipeline.

    The per-stream read-dedup-dispatch loop lives in
    `backend.core.connectors.runtime.stream_reader.StreamReader`.
    This function is now a thin wrapper that handles transaction
    setup, dispatch-lock cleanup, error classification + backoff,
    and job/connector status updates — everything else is delegated.

    Behavior is byte-for-byte identical to previous inline loop
    (verified by `test_stream_reader.py`): same file listing via
    the Source abstraction, same Documents-table dedup, same
    (category, mode) → handler dispatch, same progress/audit
    recording via `PipelineOps`.
    """
    from backend.core.connectors.jobs.dispatch import release_dispatch_lock
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers.connectors.sync_actor import run_connector_sync_actor

    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        run_connector_sync_actor(
            job_id=job_id,
            connector_id=connector_id,
            retry_token=retry_token,
            refresh_settings=_refresh_settings,
            get_session=_get_session,
            get_pipeline=_get_pipeline,
            get_loop=_get_loop,
            update_job=_update_job,
            job_result_details=_job_result_details,
            job_progress_counts=_job_progress_counts,
            update_pipeline_connector_progress=_update_pipeline_connector_progress,
            pipeline_source_progress_reporter=_pipeline_source_progress_reporter,
            announce_documents_ingested=_announce_documents_ingested,
            release_dispatch_lock=release_dispatch_lock,
            advance_pipeline_for_connector_job=_advance_pipeline_for_connector_job,
            connector_error_from_sync_result=_connector_error_from_sync_result,
            enqueue_retry=lambda args, delay: process_connector_sync.send_with_options(
                args=(args[0], args[1], project_branch_id, args[2]),
                delay=delay,
                project_branch_id=project_branch_id,
            ),
            connector_job_retry_delay_seconds=_connector_job_retry_delay_seconds,
            transient_failure_escalation_threshold=TRANSIENT_FAILURE_ESCALATION_THRESHOLD,
            listing_progress_update_every_files=LISTING_PROGRESS_UPDATE_EVERY_FILES,
            listing_progress_update_min_seconds=LISTING_PROGRESS_UPDATE_MIN_SECONDS,
            pipeline_node_progress_update_min_seconds=(PIPELINE_NODE_PROGRESS_UPDATE_MIN_SECONDS),
        )


@dramatiq.actor(queue_name="connectors", max_retries=0, time_limit=600_000)  # 10 minutes
def compute_connector_preview(
    preview_id: str,
    connector_id: str,
    project_branch_id: str | None = None,
) -> None:
    """Compute a sync preview: list files, classify, estimate cost, store result.

    As of the connector refactor, this actor routes through
    `SourceRegistry` + `stream.read_records()` so it works for any
    registered source type (Google Drive, OneDrive, future adds)
    instead of hardcoding `GoogleDriveStorageProvider`. The preview's
    file-listing path is now byte-identical to the sync worker's.
    """
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.workers.connectors.preview import run_connector_preview

    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        run_connector_preview(
            preview_id,
            connector_id,
            refresh_settings=_refresh_settings,
            get_session=_get_session,
            get_loop=_get_loop,
            listing_progress_update_every_files=LISTING_PROGRESS_UPDATE_EVERY_FILES,
            listing_progress_update_min_seconds=LISTING_PROGRESS_UPDATE_MIN_SECONDS,
        )


# ---------------------------------------------------------------------------
# DataTable compaction
# ---------------------------------------------------------------------------


@dramatiq.actor(queue_name="connectors", max_retries=2, time_limit=1_800_000)  # 30 minutes
def compact_datatable_actor(
    datatable_id: str,
    project_branch_id: str | None = None,
    enqueue_token: str | None = None,
) -> None:
    """Background compaction trigger.

    Calls :func:`backend.core.tables.transactions.compact_datatable`
    inside a session, which acquires a Postgres advisory lock for
    the duration. ``commit_append`` / ``commit_upsert`` enqueue this
    actor when ``should_compact`` returns True post-write; manual
    ``POST /tables/{id}/compact`` triggers the same actor for ops.

    ``max_retries=2`` because compaction is idempotent under the
    advisory lock — a retry just re-acquires the lock, observes
    fresh active files, and either compacts again (if a new write
    landed in between) or short-circuits via the "no active files"
    skip path. ``time_limit`` is generous because a multi-GB
    DataTable's read+rewrite can legitimately take minutes."""
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.core.tables.transactions.compaction import release_compaction_enqueue
    from backend.workers.tables.compaction import run_datatable_compaction

    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        run_datatable_compaction(
            datatable_id,
            refresh_settings=_refresh_settings,
            get_session=_get_session,
        )
    release_compaction_enqueue(datatable_id, enqueue_token)
