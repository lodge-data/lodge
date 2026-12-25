"""Turn raw internal error text into a message a person can act on.

Workers store what went wrong as text: a sync's ``error_message``, a pipeline
step's error, a run event's message. Much of that text is ``str(exc)``, so it
can carry a database driver's exception with the SQL statement, its bound
parameters and internal ids, a provider's raw JSON error body, or a Python
traceback with server file paths. That text is useful in logs and useless or
harmful on a screen.

``public_error_text`` keeps a message that is already written for people and
replaces one that looks raw with a short plain-language message: what happened
and what to do next. Raw text stays where it was stored and in the server logs.
``scrub_error_fields`` applies the same rule to every error-shaped field of a
JSON payload. The response middleware in
``backend/core/middleware/public_errors.py`` runs it on every JSON answer and
``backend/core/io/sse.py`` on every streamed event, so rows written before this
change and fields added later are covered too.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from backend.core.middleware.correlation_id import get_correlation_id

logger = logging.getLogger(__name__)

# Text that only an internal error would contain. Plain messages written for
# people never carry these, so a match means the text is raw.
_RAW_TEXT = re.compile(
    r"psycopg2?\.|psycopg\.errors|sqlalchemy\.(?:exc|orm|engine)"
    r"|\[SQL:|\[parameters:|Background on this error at:"
    r"|Traceback \(most recent call last\)|\bFile \"[^\"]+\", line \d+"
    r"|CONTEXT:\s+(?:PL/pgSQL|SQL statement)"
    r"|<HttpError \d{3}|Details: \"\[\{'"
    r"|/app/backend/|/usr/local/lib/python|/opt/venv/|site-packages/"
    # A Python object's repr, as in SQLAlchemy's "Could not refresh instance
    # '<DataTable at 0x7c23...>'": a memory address names nothing a person can act on.
    r"|<[\w.]+(?: object)? at 0x[0-9a-fA-F]+>"
)

# The same markers as bytes, to test a whole JSON body in one scan. Markers
# that quote a double quote cannot match an encoded body (JSON escapes it),
# but every raw error that carries one also carries another marker.
_RAW_BODY_MARKERS = re.compile(_RAW_TEXT.pattern.encode("ascii"))

# Where the explanatory part of a raw error ends and the dump begins.
_DUMP_START = re.compile(
    r"\[SQL:|\[parameters:|\bCONTEXT:|\bDETAIL:|\bHINT:|Details: \"|\(Background on"
)
_DB_ERROR_CLASS = re.compile(r"psycopg2?\.errors\.(\w+)|psycopg\.errors\.(\w+)")
_DB_CLASS_PREFIX = re.compile(r"^\s*\((?:psycopg2?|psycopg|sqlalchemy)[\w.]*\)\s*")
_QUALIFIED_CLASS_PREFIX = re.compile(r"^\s*(?:[a-z_]\w*\.)+[A-Z]\w*(?:Error|Exception)\b:?\s*")

# Database errors a person can fix in what they wrote (a transform's SQL, a
# column's values). Their first line names the problem without internals, so
# it is kept: "invalid input syntax for type integer: "abc"" is actionable.
_CORRECTABLE_DB_ERRORS = frozenset(
    {
        "AmbiguousColumn",
        "CardinalityViolation",
        "DatatypeMismatch",
        "DatetimeFieldOverflow",
        "DivisionByZero",
        "GroupingError",
        "InvalidDatetimeFormat",
        "InvalidTextRepresentation",
        "NumericValueOutOfRange",
        "StringDataRightTruncation",
        "SyntaxError",
        "UndefinedColumn",
        "UndefinedFunction",
        "UndefinedTable",
    }
)
_MAX_KEPT_LINE = 300

RATE_LIMITED = (
    "The connected service is limiting how fast Lodge can read from it. "
    "Wait a few minutes, then run it again."
)
NOT_ALLOWED = (
    "This run was not allowed to make one of its changes. "
    "Ask a project admin to check its access, then run it again."
)
SIGN_IN_REJECTED = (
    "The connected service rejected Lodge's sign-in. Reconnect the account, then run it again."
)
UNREACHABLE = (
    "Lodge could not reach the connected service. Check that it is online, then run it again."
)
BUSY = "Other work was changing the same data at the same time. Run it again."
NO_CONNECTION = "Lodge ran out of database connections for this run and stopped it. Run it again."
TOO_SLOW = (
    "A step took longer than Lodge allows and was stopped. Run it again, or narrow what it reads."
)
NOT_FOUND = (
    "Something this run needed no longer exists in the connected service. "
    "Check the source, then run it again."
)
PROVIDER_FAILED = (
    "The connected service returned an error. Run it again later. "
    "If it keeps failing, check the service's status."
)
INTERNAL = (
    "Lodge hit an internal error. Run it again. "
    "If it keeps failing, contact support with the time it happened."
)

# First match wins, so the specific kinds come before the broad ones.
_KINDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"rate ?limit|ratelimit|too many requests|\b429\b|quota|resource_exhausted",
            re.I,
        ),
        RATE_LIMITED,
    ),
    (
        re.compile(r"statement timeout|querycanceled|canceling statement due to statement", re.I),
        TOO_SLOW,
    ),
    # SQLAlchemy's pool timeout says "connection timed out", which the broad
    # timeout kind below would misreport as an unreachable service.
    (re.compile(r"QueuePool limit|pool limit of size", re.I), NO_CONNECTION),
    (
        re.compile(
            r"deadlock|lock ?not ?available|lock timeout|could not obtain lock"
            r"|serialization ?failure|could not serialize",
            re.I,
        ),
        BUSY,
    ),
    (
        re.compile(
            r"insufficient ?privilege|permission denied|\b403\b|forbidden"
            r"|requires current authority|row-level security|42501",
            re.I,
        ),
        NOT_ALLOWED,
    ),
    (
        re.compile(
            r"\b401\b|unauthori[sz]ed|invalid_grant|invalid credentials"
            r"|authentication failed|token (?:has )?expired",
            re.I,
        ),
        SIGN_IN_REJECTED,
    ),
    (
        re.compile(
            r"timed? ?out|timeout|connection (?:reset|refused|aborted)|connecterror"
            r"|name resolution|network is unreachable|remotedisconnected",
            re.I,
        ),
        UNREACHABLE,
    ),
    (re.compile(r"<HttpError 404|\b404\b", re.I), NOT_FOUND),
    (
        re.compile(
            r"<HttpError 5\d\d|\b50[0-4]\b|service unavailable|bad gateway|server error", re.I
        ),
        PROVIDER_FAILED,
    ),
)


def looks_raw(text: str) -> bool:
    """True when ``text`` carries internals no person should be shown."""
    return bool(_RAW_TEXT.search(text))


def _head(text: str) -> str:
    """The part of a raw error that says what went wrong, without the dump."""
    stripped = text.strip()
    if stripped.startswith("Traceback (most recent call last)"):
        lines = [line for line in stripped.splitlines() if line.strip()]
        return lines[-1].strip() if lines else ""
    match = _DUMP_START.search(stripped)
    return stripped[: match.start()].strip() if match else stripped


def _kept_db_line(text: str, head: str) -> str | None:
    """A correctable database error's first line, or None for any other error."""
    match = _DB_ERROR_CLASS.search(text)
    if match is None or (match.group(1) or match.group(2)) not in _CORRECTABLE_DB_ERRORS:
        return None
    line = _DB_CLASS_PREFIX.sub("", head).splitlines()[0] if head else ""
    line = _QUALIFIED_CLASS_PREFIX.sub("", line).strip()
    if not line or looks_raw(line) or len(line) > _MAX_KEPT_LINE:
        return None
    return line


def advice_for_kind(kind: str) -> str | None:
    """The plain message for an error class name such as ``InsufficientPrivilege``.

    None when the name says nothing a person can act on (``RuntimeError``).
    """
    for pattern, message in _KINDS:
        if pattern.search(kind):
            return message
    return None


def public_error_text(text: str) -> str:
    """The message to show a person for stored error ``text``."""
    if not text or not looks_raw(text):
        return text
    head = _head(text)
    kept = _kept_db_line(text, head)
    if kept is not None:
        return kept
    db_class = _DB_ERROR_CLASS.search(text)
    classified = f"{head} {db_class.group(0) if db_class else ''}"
    return advice_for_kind(classified) or INTERNAL


# Keys whose string values are errors, reasons or status text, never a
# person's own content. Only these are rewritten, so a document or table cell
# that happens to quote a traceback is returned as written.
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_ERROR_KEY = re.compile(
    r"(?:^|_)(?:error|errors|exception|failure|failures|reason|detail|traceback"
    r"|stacktrace|diagnostic|diagnostics)(?:$|_)"
    r"|^(?:message|status_message|summary|terminal_error_summary|last_message)$"
)


def _is_error_key(key: str) -> bool:
    """``error_message`` and ``errorMessage`` alike."""
    return _ERROR_KEY.search(_CAMEL_BOUNDARY.sub("_", key).lower()) is not None


def scrub_error_fields(
    value: Any, *, error_context: bool = False, replaced: list[str] | None = None
) -> Any:
    """Return ``value`` with every raw error string under an error key replaced.

    Each raw string that was replaced is appended to ``replaced`` when given.
    """
    if isinstance(value, dict):
        return {
            key: scrub_error_fields(
                item,
                error_context=error_context or (isinstance(key, str) and _is_error_key(key)),
                replaced=replaced,
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            scrub_error_fields(item, error_context=error_context, replaced=replaced)
            for item in value
        ]
    if error_context and isinstance(value, str):
        public = public_error_text(value)
        if replaced is not None and public != value:
            replaced.append(value)
        return public
    return value


def scrub_json_body(body: bytes, *, source: str) -> bytes | None:
    """The JSON ``body`` with raw error text replaced, or None when nothing changed.

    One byte scan settles the normal case. Only a body that carries a raw
    marker is parsed and rewritten. Every raw string replaced is logged in
    full with ``source`` (the request path or stream) and the request's
    correlation id, so support can still find what people were not shown.
    """
    if not _RAW_BODY_MARKERS.search(body):
        return None
    try:
        payload = json.loads(body)
    except ValueError:
        return None
    replaced: list[str] = []
    scrubbed = scrub_error_fields(payload, replaced=replaced)
    if not replaced:
        return None
    from backend.core.connectors.sources.errors import redact_secrets

    # repr keeps the record on one line, so stored text cannot forge log lines.
    logger.warning(
        "Withheld raw error text from %s correlation_id=%s (%d field(s)): %s",
        source,
        get_correlation_id(),
        len(replaced),
        " | ".join(repr(redact_secrets(raw)) for raw in replaced),
    )
    return json.dumps(scrubbed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


__all__ = [
    "BUSY",
    "INTERNAL",
    "NO_CONNECTION",
    "NOT_ALLOWED",
    "NOT_FOUND",
    "PROVIDER_FAILED",
    "RATE_LIMITED",
    "SIGN_IN_REJECTED",
    "TOO_SLOW",
    "UNREACHABLE",
    "advice_for_kind",
    "looks_raw",
    "public_error_text",
    "scrub_error_fields",
    "scrub_json_body",
]
