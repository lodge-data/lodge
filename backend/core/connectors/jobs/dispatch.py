"""Shared dispatch and error helpers for connector syncs.

Used by:
- the managed-pipeline connector step runtime (the only path that starts a sync)
- the worker actor (error categorization in the failure path)

Single source of truth for the IngestionJob row shape, the dramatiq actor
invocation, the per-connector dispatch lock, and the error taxonomy.
"""

import json
import logging
import uuid
from typing import TYPE_CHECKING, Any, Optional

from redis.exceptions import WatchError
from sqlmodel import Session
from starlette.exceptions import HTTPException

from backend.core.clients.redis import get_redis
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_unreadable_selection,
    truncate_error_message,
)
from backend.core.project_branches.namespace import branch_mutable_key
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import CONNECTOR_SYNC_JOB_TYPE, IngestionJob
from backend.models.projects.projects import Project

if TYPE_CHECKING:
    from backend.core.connectors.sources.base import Source

logger = logging.getLogger(__name__)

# Connector sync lock TTL: matches the actor's time_limit (4h) so a stuck
# worker can't be permanently blocked from re-running.
LOCK_TTL_SECONDS = 14400
# Number of consecutive transient failures that escalates a connector to a
# terminal error state. Tunable; matches the v1 plan.
TRANSIENT_FAILURE_ESCALATION_THRESHOLD = 5

DRAMATIQ_NAMESPACE = "dramatiq"
CONNECTOR_SYNC_QUEUE = "connectors"
CONNECTOR_SYNC_ACTOR = "process_connector_sync"


def categorize_connector_error(
    exc: BaseException,
    source: Optional["Source"] = None,
) -> ConnectorError:
    """Classify a sync failure into a `ConnectorError`.

    Two-stage dispatch:
    1. If a `Source` was successfully constructed, delegate to its
       `categorize_error` — the source owns its own taxonomy and
       knows about its SDK's exception types.
    2. Otherwise, fall back to the generic classification below
       (used for errors that happen before source construction:
       registry lookup misses, decryption failures, etc.).

    Terminal errors require user intervention (re-authorize, fix folder ID).
    Transient errors are subject to exponential backoff and eventual
    escalation if they persist.
    """
    # A denied Lodge connection cannot be repaired by retrying the same
    # credentials. This can arise both before source construction and during
    # a sync when access is rechecked. Provider HTTP errors are classified by
    # the source below; this branch is for Lodge's own access boundary.
    if isinstance(exc, HTTPException) and exc.status_code == 403:
        return ConnectorError.from_kind(
            ConnectorErrorKind.PERMISSION_DRIFT,
            message=truncate_error_message(exc),
        )
    # Reading none of a connection's chosen items is Lodge's own verdict, so
    # it is classified the same for every source, including ones whose own
    # classifier does not know it.
    unreadable = classify_unreadable_selection(exc)
    if unreadable is not None:
        return unreadable
    if source is not None:
        return source.categorize_error(exc)

    # Pre-source-construction fallback. Reuses the cross-source
    # baseline classifier (Fernet decryption + connection family)
    # so credentials errors and obvious network failures still
    # land in the right bucket; everything else is unknown until a
    # source identifies it.
    common = classify_common_errors(exc)
    if common is not None:
        return common
    return ConnectorError.from_kind(
        ConnectorErrorKind.UNKNOWN,
        message=truncate_error_message(exc),
    )


def connector_lock_key(connector_id: uuid.UUID) -> str:
    return branch_mutable_key("lodge:connector_sync", connector_id)


def connector_dead_letter_messages_key() -> str:
    """Return the Redis hash that stores dead connector-sync messages."""

    return f"{DRAMATIQ_NAMESPACE}:{CONNECTOR_SYNC_QUEUE}.XQ.msgs"


def connector_sync_dispatch_is_dead_lettered(
    job_id: uuid.UUID,
    connector_id: uuid.UUID,
    *,
    retry_token: str | None = None,
) -> bool:
    """Return whether Dramatiq dead-lettered this exact connector job.

    Pending jobs are normally active work and must not be resumed. This is the
    narrow exception: the broker has rejected the exact actor invocation before
    the worker could transition its durable job row out of ``pending``.
    """

    expected_job_id = str(job_id)
    expected_connector_id = str(connector_id)
    try:
        redis = get_redis()
        for _, encoded_message in redis.hscan_iter(connector_dead_letter_messages_key()):
            try:
                raw_message = _redis_text(encoded_message)
                message = json.loads(raw_message) if raw_message is not None else None
            except (TypeError, ValueError, UnicodeDecodeError):
                continue
            if not isinstance(message, dict):
                continue
            raw_kwargs = message.get("kwargs")
            kwargs: dict[str, Any] = raw_kwargs if isinstance(raw_kwargs, dict) else {}
            raw_args = message.get("args")
            args: list[Any] = raw_args if isinstance(raw_args, list) else []
            message_job_id = kwargs.get("job_id", args[0] if len(args) > 0 else None)
            message_connector_id = kwargs.get("connector_id", args[1] if len(args) > 1 else None)
            message_retry_token = kwargs.get("retry_token", args[3] if len(args) > 3 else None)
            if (
                message.get("queue_name") == CONNECTOR_SYNC_QUEUE
                and message.get("actor_name") == CONNECTOR_SYNC_ACTOR
                and message_job_id == expected_job_id
                and message_connector_id == expected_connector_id
                and (retry_token is None or message_retry_token == retry_token)
            ):
                return True
    except Exception:
        logger.exception(
            "Failed to inspect connector dead letters for job=%s connector=%s",
            job_id,
            connector_id,
        )
    return False


def _lock_owner_value(owner_job_id: uuid.UUID | str) -> str:
    return str(owner_job_id)


def _redis_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def acquire_dispatch_lock(connector_id: uuid.UUID) -> bool:
    """Try to acquire the per-connector dispatch lock. Returns True if won."""
    return bool(
        get_redis().set(
            connector_lock_key(connector_id),
            "1",
            nx=True,
            ex=LOCK_TTL_SECONDS,
        )
    )


def bind_dispatch_lock_owner(connector_id: uuid.UUID, job_id: uuid.UUID | str) -> None:
    """Bind an already-acquired connector lock to the IngestionJob that owns it."""
    try:
        get_redis().set(
            connector_lock_key(connector_id),
            _lock_owner_value(job_id),
            xx=True,
            ex=LOCK_TTL_SECONDS,
        )
    except Exception:
        logger.exception("Failed to bind dispatch lock owner for %s job=%s", connector_id, job_id)


def dispatch_lock_owner(connector_id: uuid.UUID) -> str | None:
    """Return the current per-connector dispatch lock owner, if Redis is reachable."""
    try:
        return _redis_text(get_redis().get(connector_lock_key(connector_id)))
    except Exception:
        logger.exception("Failed to read dispatch lock owner for %s", connector_id)
        return None


def renew_owned_dispatch_lock(connector_id: uuid.UUID, job_id: uuid.UUID) -> bool:
    """Extend a queued job's lock only while it is still the recorded owner."""
    redis = get_redis()
    key = connector_lock_key(connector_id)
    for _ in range(3):
        try:
            with redis.pipeline() as pipe:
                pipe.watch(key)
                if _redis_text(pipe.get(key)) != str(job_id):
                    pipe.unwatch()
                    return False
                pipe.multi()
                pipe.expire(key, LOCK_TTL_SECONDS)
                return bool(pipe.execute()[0])
        except WatchError:
            continue
    return False


def recover_stale_dispatch_lock(session: Session, connector_id: uuid.UUID) -> bool:
    """Release a connector dispatch lock owned by a terminal job.

    Redis locks normally disappear in the worker completion path. If the process
    exits between marking the job terminal and deleting the lock, future manual,
    scheduled, and pipeline dispatches must not be blocked for the full lock TTL.
    """

    owner = dispatch_lock_owner(connector_id)
    if owner is None or owner == "1":
        return False
    try:
        owner_job_id = uuid.UUID(owner)
    except ValueError:
        return False
    job = session.get(IngestionJob, owner_job_id)
    if job is None or job.connector_id != connector_id:
        return False
    if job.status not in {"complete", "failed", "cancelled"}:
        return False
    release_dispatch_lock(connector_id, owner_job_id=owner_job_id)
    return True


def release_dispatch_lock(
    connector_id: uuid.UUID,
    owner_job_id: uuid.UUID | str | None = None,
) -> None:
    try:
        redis = get_redis()
        key = connector_lock_key(connector_id)
        if owner_job_id is None:
            redis.delete(key)
            return
        expected = _lock_owner_value(owner_job_id)
        while True:
            try:
                with redis.pipeline() as pipe:
                    pipe.watch(key)
                    current = _redis_text(pipe.get(key))
                    if current not in {expected, "1"}:
                        pipe.unwatch()
                        return
                    pipe.multi()
                    pipe.delete(key)
                    pipe.execute()
                    return
            except WatchError:
                continue
    except Exception:
        logger.exception("Failed to release dispatch lock for %s", connector_id)


def dispatch_connector_sync(
    session: Session,
    connector: ConnectorConfig,
    *,
    started_by: Optional[uuid.UUID] = None,
    config_overrides: Optional[dict[str, Any]] = None,
    dispatch_context: Optional[dict[str, Any]] = None,
    reprocess: bool = False,
    background: bool = False,
    job_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create an IngestionJob row for a pipeline step and enqueue process_connector_sync.

    Data enters Lodge only through runs of managed pipelines, so the dispatch
    context must name the pipeline run and step this sync belongs to. Any
    other caller is refused with ``ConnectorSyncOutsidePipelineError``.

    The caller is responsible for holding the dispatch lock: call
    `acquire_dispatch_lock` first and handle the False case.

    Returns the new job_id. Commits the IngestionJob row before returning.
    """
    # Imported here to avoid pulling dramatiq into modules that only need the
    # lock helpers (e.g. the dispatch.py-importing scheduler boot path).
    from backend.workers.ingest import process_connector_sync

    run_id, node_key = require_pipeline_dispatch_context(dispatch_context)
    actor_id = _resolve_connector_dispatch_actor(session, connector, started_by=started_by)
    if connector.account_id:
        from backend.core.connectors.security.accounts import load_connector_credentials

        load_connector_credentials(
            session,
            connector,
            actor_id=actor_id,
            background=background,
            config={**(connector.config_json or {}), **(config_overrides or {})},
        )
    job_id = job_id or uuid.uuid4()
    job = IngestionJob(
        id=job_id,
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        started_by=actor_id,
        job_type=CONNECTOR_SYNC_JOB_TYPE,
        connector_id=connector.id,
        pipeline_run_id=run_id,
        pipeline_node_key=node_key,
        result_details={
            key: value
            for key, value in {
                "connector_config_overrides": config_overrides or None,
                "dispatch_context": dispatch_context,
                "connection_background": background,
                # Re-ingest files the source reports unchanged, e.g. after a
                # connector's rendering improved.
                "reprocess": True if reprocess else None,
            }.items()
            if value is not None
        },
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    job_id = job.id
    bind_dispatch_lock_owner(connector.id, job_id)

    # Always a full reconcile — the sync worker reads existing documents
    # and skips unchanged files itself. Passing a since-cursor here used
    # to cause files that were never successfully ingested to be silently
    # skipped forever.
    process_connector_sync.send(
        job_id=str(job_id),
        connector_id=str(connector.id),
        project_branch_id=current_project_branch_argument(),
    )
    logger.info(
        "Dispatched connector sync: connector=%s job=%s",
        connector.id,
        job_id,
    )
    return job_id


class ConnectorSyncOutsidePipelineError(ValueError):
    """A connector sync was requested without the pipeline run it belongs to."""


def require_pipeline_dispatch_context(
    dispatch_context: Optional[dict[str, Any]],
) -> tuple[uuid.UUID, str]:
    """The managed-pipeline run and step that own the sync; refuses anything else."""
    context = dispatch_context or {}
    node_key = context.get("pipeline_node_key")
    try:
        run_id = uuid.UUID(str(context.get("pipeline_run_id")))
    except ValueError:
        run_id = None
    if (
        context.get("source") != "managed_pipeline"
        or run_id is None
        or not isinstance(node_key, str)
        or not node_key
    ):
        raise ConnectorSyncOutsidePipelineError(
            "A connection syncs only as a step of a pipeline run. Run a pipeline "
            "that uses this connection instead."
        )
    return run_id, node_key


def _resolve_connector_dispatch_actor(
    session: Session,
    connector: ConnectorConfig,
    *,
    started_by: uuid.UUID | None,
) -> uuid.UUID:
    if started_by is not None:
        return started_by
    project = session.get(Project, connector.project_id)
    if project is None:
        raise ValueError("connector project is missing")
    if project.owner_id is None:
        raise ValueError("connector project has no owner for dispatch attribution")
    return project.owner_id
