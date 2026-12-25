"""Structured logging setup.

When `LODGE_LOG_FORMAT=json` is set, logs are emitted as one JSON
object per line so log aggregators (Loki, Fluent Bit, Datadog, etc.)
can parse them without regex. The default text format is a compact
human-readable layout that also includes the correlation ID.

Both formats inject the current request's correlation ID (if any),
so operators can `grep <cid>` through either log style and trace a
single request across api + worker.

We do not depend on a third-party logger like structlog or loguru —
the stdlib `logging` module plus a small custom Formatter is enough
and avoids another dependency.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from backend.config import settings


def _current_correlation_id() -> str | None:
    """Read the active correlation ID from the contextvar.

    Imported lazily so this module has no hard dependency on the
    middleware (tests can exercise the formatters standalone).
    """
    try:
        from backend.core.middleware.correlation_id import get_correlation_id

        return get_correlation_id()
    except Exception:
        return None


def _current_tenant_id() -> str | None:
    """Read the active tenant ID — ``None`` when the
    request didn't carry an ``X-Tenant-Id`` header or when the
    code is running outside a request context."""
    try:
        from backend.core.middleware.tenant_context import get_tenant_id

        tid = get_tenant_id()
        return str(tid) if tid is not None else None
    except Exception:
        return None


def _current_project_id() -> str | None:
    """Read the active project ID — ``None`` when the
    request URL isn't project-scoped."""
    try:
        from backend.core.middleware.project_context import get_project_id

        pid = get_project_id()
        return str(pid) if pid is not None else None
    except Exception:
        return None


class CorrelationIdFilter(logging.Filter):
    """Attach ``correlation_id``, ``tenant_id``, ``project_id`` to
    every LogRecord.

    The text formatter references ``%(correlation_id)s``, so every
    record needs that attribute set or formatting fails with
    KeyError. Records outside a request context get ``-`` as a
    visual placeholder so operators can still grep cleanly
    (``grep '[abc-123]'`` vs ``grep '[-]'``).

    ``tenant_id`` + ``project_id`` land on the record as
    attributes too but only render in the JSON formatter by
    default — the text-format prefix stays compact. Callers who
    want them in text can include ``%(tenant_id)s`` /
    ``%(project_id)s`` in a custom format string.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        cid = _current_correlation_id()
        record.correlation_id = cid if cid else "-"
        record.tenant_id = _current_tenant_id()
        record.project_id = _current_project_id()
        return True


class TextFormatter(logging.Formatter):
    """Compact human-readable formatter that includes the correlation ID.

    Format: `2026-04-09T15:10:52 INFO backend.api.foo [correlation-id]: message`

    The correlation ID is wrapped in square brackets so it's visually
    distinct from the rest of the log line and greppable with a
    literal `[abc-123]` pattern.
    """

    def __init__(self) -> None:
        super().__init__(
            fmt="%(asctime)s %(levelname)s %(name)s [%(correlation_id)s]: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
        )


class JSONFormatter(logging.Formatter):
    """Format log records as one-line JSON objects.

    Includes timestamp, level, logger name, message, and any extra
    structured fields the caller passed via `extra={...}`. Exception
    info is rendered as a multi-line "exc_info" field.
    """

    # Standard LogRecord attributes that should not be included in the
    # extras dict (they're already represented as top-level keys).
    _RESERVED = frozenset(
        {
            "args",
            "asctime",
            "correlation_id",
            "tenant_id",
            "project_id",
            "created",
            "exc_info",
            "exc_text",
            "filename",
            "funcName",
            "levelname",
            "levelno",
            "lineno",
            "message",
            "module",
            "msecs",
            "msg",
            "name",
            "pathname",
            "process",
            "processName",
            "relativeCreated",
            "stack_info",
            "thread",
            "threadName",
            "taskName",
        }
    )

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }

        cid = _current_correlation_id()
        if cid is not None:
            payload["correlation_id"] = cid
        # Only emit tenant_id / project_id when they're set —
        # every log line on a non-project-scoped request would
        # otherwise carry ``"project_id": null`` bloat.
        tid = _current_tenant_id()
        if tid is not None:
            payload["tenant_id"] = tid
        pid = _current_project_id()
        if pid is not None:
            payload["project_id"] = pid

        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)

        # Pull anything the caller attached via logger.info(..., extra={...}).
        for key, value in record.__dict__.items():
            if key in self._RESERVED or key.startswith("_"):
                continue
            try:
                json.dumps(value)
                payload[key] = value
            except (TypeError, ValueError):
                payload[key] = repr(value)

        return json.dumps(payload, default=str)


# The Azure SDK logs every storage/identity request at INFO as a multi-line
# dump of the URL, method, and each header. Those continuation lines carry no
# logger name, so they cannot be filtered downstream; at root INFO they were the
# bulk of worker/scheduler/API output and would dominate the shipped log volume.
# Failed requests still surface as SDK exceptions and WARNING records.
_NOISY_SDK_LOGGERS = ("azure.core.pipeline.policies.http_logging_policy",)


def quiet_noisy_sdk_loggers() -> None:
    """Raise per-request SDK loggers to WARNING in every process entry point."""
    for name in _NOISY_SDK_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


class _CompactSkippedMessageFilter(logging.Filter):
    """Log a skipped Dramatiq message as ``actor(message_id)``, not its arguments.

    Resource metering and rollout admission skip and requeue a message on every
    blocked attempt. Dramatiq's own warning renders the whole message, whose
    arguments can run to kilobytes, so a deferred backlog repeating every minute
    dominated worker output and shipped log volume.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            record.msg == "Message %s was skipped."
            and isinstance(record.args, tuple)
            and len(record.args) == 1
        ):
            message = record.args[0]
            actor = getattr(message, "actor_name", None)
            message_id = getattr(message, "message_id", None)
            if actor and message_id:
                record.args = (f"{actor}({message_id})",)
        return True


def compact_dramatiq_skip_logs() -> None:
    """Install the skipped-message compaction on Dramatiq's worker-thread logger."""
    worker_logger = logging.getLogger("dramatiq.worker.WorkerThread")
    if not any(isinstance(f, _CompactSkippedMessageFilter) for f in worker_logger.filters):
        worker_logger.addFilter(_CompactSkippedMessageFilter())


def configure_logging() -> None:
    """Install the structured logging handler on the root logger.

    Installs JSONFormatter when LODGE_LOG_FORMAT=json, otherwise
    installs the TextFormatter. Both attach a CorrelationIdFilter so
    every log record carries the active request's correlation ID.

    Safe to call multiple times — clears handlers before installing
    new ones.
    """
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # httpx logs every request line at INFO including the full URL. Outbound
    # URLs carry credentials in the query string -- basemap tile sources put
    # the API key there, and it is the only place an operator can put it since
    # the egress helper takes no headers -- so at root INFO the key would be
    # written to stdout on every cache miss and shipped to the log sink.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    quiet_noisy_sdk_loggers()

    handler = logging.StreamHandler(sys.stdout)
    if settings.log_format.lower() == "json":
        handler.setFormatter(JSONFormatter())
    else:
        handler.setFormatter(TextFormatter())
    handler.addFilter(CorrelationIdFilter())
    # Replace any handlers that may have been added by basicConfig.
    root.handlers = [handler]
