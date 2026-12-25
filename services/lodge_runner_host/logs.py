"""Logging setup: one line per event, with secrets redacted before any handler sees them."""

from __future__ import annotations

import logging
import re
import sys

# Capability URLs carry their bearer token in the path; keep only the route prefix.
_CAPABILITY_RE = re.compile(r"(/api/(?:media|objects)/)[^\s\"'<>?#]+")
# Runner tokens have a fixed prefix; never let one reach a log line.
_RUNNER_TOKEN_RE = re.compile(r"lmr_[0-9A-Za-z]+")
_REDACTED = "<redacted>"
# Loggers that may print request URLs, in addition to this package's loggers.
_THIRD_PARTY_LOGGERS = ("httpx", "httpcore")
_HANDLER_MARK = "_lodge_runner_host_handler"
_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def redact(text: str) -> str:
    """Remove capability tokens and runner tokens from free text."""
    text = _CAPABILITY_RE.sub(r"\1" + _REDACTED, text)
    return _RUNNER_TOKEN_RE.sub("lmr_" + _REDACTED, text)


class RedactingFilter(logging.Filter):
    """Rewrite each record's final message with secrets removed.

    Attached to the emitting loggers (not only to handlers) so every handler,
    including test capture handlers, receives the redacted text.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        record.msg = redact(message)
        record.args = None
        return True


class SingleLineFormatter(logging.Formatter):
    """Format records on exactly one line by escaping embedded newlines."""

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace("\r", "\\r").replace("\n", "\\n")


_FILTER = RedactingFilter()


def get_logger(name: str) -> logging.Logger:
    """Return a module logger that redacts secrets before handlers run."""
    logger = logging.getLogger(name)
    if _FILTER not in logger.filters:
        logger.addFilter(_FILTER)
    return logger


def install_third_party_redaction() -> None:
    """Redact URLs that HTTP libraries log on their own loggers."""
    for name in _THIRD_PARTY_LOGGERS:
        get_logger(name)


def remove_host_handlers() -> None:
    """Remove handlers installed by configure_logging (idempotent setup, test cleanup)."""
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(handler)


def configure_logging(level: int = logging.INFO) -> None:
    """Send all logs to stdout, one line per event."""
    root = logging.getLogger()
    remove_host_handlers()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SingleLineFormatter(_FORMAT))
    handler.addFilter(_FILTER)
    setattr(handler, _HANDLER_MARK, True)
    root.addHandler(handler)
    root.setLevel(level)
    install_third_party_redaction()
    # httpx logs every request at INFO; keep it at WARNING to avoid noise.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
