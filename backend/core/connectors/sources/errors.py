"""Connector error taxonomy.

Every `Source.categorize_error(exc)` call returns a `ConnectorError`
with a `kind` from `ConnectorErrorKind`. The worker uses `kind` for
the `connector_configs.last_error_kind` column (which the admin UI
surfaces) and `is_terminal` to decide whether to escalate to a
permanent failure or schedule a retry. `retry_after`, when set,
overrides the worker's exponential backoff for this single failure
— used by HTTP 429 responses with a `Retry-After` header.

The taxonomy is intentionally small. Each kind exists because some
operator action or recovery path differs from the others:

- `auth_revoked`: re-authorize. Terminal — retrying with the same
  refresh token will not work.
- `permission_drift`: restore provider access or pick a new scope.
  Terminal because the connector token may still be valid, but the
  selected folder/file/table is no longer readable by that identity.
- `credentials_corrupted`: re-enter or re-authorize credentials.
  Terminal because the encrypted blob can't be repaired.
- `folder_not_found`: fix the configured folder/scope. Terminal.
- `schema_mismatch`: the operator's allowlist references a
  table/column that doesn't exist or whose schema is unreadable.
  Terminal — operator must edit config.
- `config_invalid`: a known-bad value in `config_json`
  (port=0, empty allowlist, etc.). Terminal.
- `rate_limited`: backoff and retry. Honors `Retry-After`.
- `upstream_5xx`: backoff and retry. Generic upstream outage.
- `network`: backoff and retry. Connection-level failure.
- `resource_exhausted`: local disk, memory, or file-descriptor capacity
  is exhausted. Terminal until an operator restores capacity.
- `runtime_environment`: a required local runtime file, such as the TLS
  certificate bundle, is missing. Terminal until the runtime is repaired.
- `not_implemented`: code path that hasn't been built. Terminal —
  retrying can't make a missing implementation appear.
- `unknown_connector_type`: registry lookup miss. Terminal.
- `unknown`: fallback. Transient by default; if it persists past
  the escalation threshold the worker promotes it to terminal.

Adding a new kind: add it to the enum, update each `Source.categorize_error`
that wants to emit it, and update `test_error_taxonomy.py` to cover it.
"""

from __future__ import annotations

import errno
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional

from backend.core.connectors.sources.skipped_items import ConfiguredItemsUnreadable

if TYPE_CHECKING:
    import httpx  # noqa: F401  # used in type hints only

# Cap on the persisted error-message length. The DB column is
# unbounded text; the cap only stops a provider's whole HTML error page
# or a wrapped stack trace from being stored. It sits well above Lodge's
# own messages, which name every item they skipped, so those are never
# cut off. Run health shows a plain summary and keeps this text as detail.
MAX_ERROR_MESSAGE_LEN = 4000

# Maximum delay we'll honor from an upstream `Retry-After` header.
# Without a cap, a misbehaving upstream returning a huge value would
# silently defer the next sync indefinitely (a denial-of-service vector
# against the operator's own connector). 24 hours matches the
# exponential-backoff cap in `process_connector_sync`.
MAX_RETRY_AFTER_SECONDS: float = 24 * 3600

# Patterns that flag credential-shaped substrings the worker must not
# persist or log. Source-side exception strings can embed connection
# strings, OAuth bearer tokens, and API keys; redacting at the
# `ConnectorError.message` boundary keeps secrets out of both the
# `connector_configs.last_error_*` columns and the operator-visible
# preview/job rows.
_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # libpq-style `password=<value>` key/value pairs in error strings
    (re.compile(r"(password\s*=\s*)\S+", re.IGNORECASE), r"\1[REDACTED]"),
    # URL userinfo (`postgres://user:pass@host`) — keep host visible
    (re.compile(r"(://)[^\s/@]+:[^\s/@]+@"), r"\1[REDACTED]@"),
    # Google API keys (40-char fixed prefix `AIza`)
    (re.compile(r"AIza[0-9A-Za-z_\-]{35}"), "[REDACTED]"),
    # Google OAuth access tokens (`ya29.` prefix)
    (re.compile(r"ya29\.[0-9A-Za-z_\-]+"), "[REDACTED]"),
    # Bearer tokens (case-insensitive `Bearer <token>`)
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\._\-]+"), r"\1[REDACTED]"),
    # AWS access key IDs — `AKIA` for IAM users, `ASIA` for STS
    # session keys. The 16-char body is uppercase-alphanumeric. AKIDs
    # are not themselves secret (the secret access key is the
    # confidential half) but they identify the IAM principal and are
    # a compliance concern in regulated contexts; surfaced by
    # InvalidAccessKeyId / SignatureDoesNotMatch responses from S3.
    (re.compile(r"(AKIA|ASIA)[0-9A-Z]{16}"), "[REDACTED]"),
    # Credentials passed as query or form parameters (`?api_key=...&sig=...`)
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?token|client[_-]?secret|token|secret"
            r"|signature|sig)=)[^&\s'\"]+"
        ),
        r"\1[REDACTED]",
    ),
    # An `Authorization:` header echoed back, with or without its scheme
    (re.compile(r"(?i)(authorization:\s*)(?:\w+\s+)?\S+"), r"\1[REDACTED]"),
    # JSON Web Tokens: three base64url segments, the first a `{"` header
    (re.compile(r"\bey[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), "[REDACTED]"),
    # Slack (`xoxb-`), GitHub (`ghp_`, `gho_`, ...) and `sk-` style secret keys
    (re.compile(r"\b(?:xox[abprs]|gh[pousr]|sk)[-_][A-Za-z0-9_-]{10,}"), "[REDACTED]"),
)


def redact_secrets(value: str) -> str:
    """Strip credential-shaped substrings from an error message.

    Conservative: only well-known shapes that map to credentials
    are removed. Operator-readable detail (status codes, table
    names, host names without userinfo) is preserved so the
    error message stays diagnostic.
    """
    for pattern, replacement in _REDACTION_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def truncate_error_message(exc: BaseException) -> str:
    """Format and truncate an exception for persistence.

    Combines `str(exc)`, redaction, and the length cap so every
    `categorize_error` call produces a consistent message shape.
    """
    return redact_secrets(str(exc))[:MAX_ERROR_MESSAGE_LEN]


def _retry_after_value(raw: Any) -> Optional[float]:
    """Seconds named by one ``Retry-After``-style value: delta-seconds or an HTTP date."""

    text = str(raw).strip()
    try:
        value = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        value = (when - datetime.now(timezone.utc)).total_seconds()
    if not math.isfinite(value) or value < 0:
        return None
    return value


def parse_retry_after(headers: Any) -> Optional[float]:
    """The longest wait an upstream asked for, from any mapping of response headers.

    Handles plain ``dict`` (googleapiclient's ``resp.headers``) and
    ``httpx.Headers``. Reads ``Retry-After`` (delta-seconds or HTTP date) and
    every scoped ``*-retry-after`` header, such as Azure's
    ``x-ms-ratelimit-microsoft.costmanagement-entity-retry-after``; the longest
    wait wins because each one names a limit the caller must respect.

    The returned value is clamped to ``[0, MAX_RETRY_AFTER_SECONDS]``, and
    NaN, infinity, negative and past-date values are dropped, so a malicious
    upstream can't time-bomb the scheduler.
    """
    if headers is None:
        return None
    waits = [
        wait
        for name, raw in headers.items()
        if str(name).lower() == "retry-after" or str(name).lower().endswith("-retry-after")
        if (wait := _retry_after_value(raw)) is not None
    ]
    if not waits:
        return None
    return min(max(waits), MAX_RETRY_AFTER_SECONDS)


def classify_unreadable_selection(exc: BaseException) -> Optional["ConnectorError"]:
    """Classify a sync that could read none of the items it is set to read.

    A login that lost an item is classified the way a single refusal of it
    would be: missing (404) or no longer shared (403). Both are terminal,
    since retrying cannot bring the item back. None for any other error.
    """
    unreadable = next(
        (
            item
            for item in _walk_exception_chain(exc)
            if isinstance(item, ConfiguredItemsUnreadable)
        ),
        None,
    )
    if unreadable is None:
        return None
    return ConnectorError.from_kind(
        ConnectorErrorKind.PERMISSION_DRIFT
        if unreadable.status_code == 403
        else ConnectorErrorKind.FOLDER_NOT_FOUND,
        message=truncate_error_message(unreadable),
    )


def classify_common_errors(exc: BaseException) -> Optional["ConnectorError"]:
    """Classify the cross-source baseline: Fernet decryption + connection family.

    Every source's `categorize_error` starts with the same boilerplate:
    check for `cryptography.fernet.InvalidToken` (terminal), then for
    `(ConnectionError, TimeoutError, OSError)` (transient network).
    Centralizing the check here keeps the per-source classifier
    focused on its SDK's exception types.

    Returns None when the exception isn't covered by the baseline —
    callers continue with their SDK-specific checks.
    """
    try:
        from cryptography.fernet import InvalidToken
    except ImportError:  # pragma: no cover - cryptography always present
        InvalidToken = None  # type: ignore[assignment,misc]

    unreadable = classify_unreadable_selection(exc)
    if unreadable is not None:
        return unreadable
    exceptions = tuple(_walk_exception_chain(exc))
    if InvalidToken is not None and any(isinstance(item, InvalidToken) for item in exceptions):
        return ConnectorError.from_kind(
            ConnectorErrorKind.CREDENTIALS_CORRUPTED,
            message=truncate_error_message(exc),
        )
    if any(_is_resource_exhaustion(item) for item in exceptions):
        return ConnectorError.from_kind(
            ConnectorErrorKind.RESOURCE_EXHAUSTED,
            message=truncate_error_message(exc),
        )
    if any(_is_runtime_environment_error(item) for item in exceptions):
        return ConnectorError.from_kind(
            ConnectorErrorKind.RUNTIME_ENVIRONMENT,
            message=truncate_error_message(exc),
        )
    if any(isinstance(item, (ConnectionError, TimeoutError, OSError)) for item in exceptions):
        return ConnectorError.from_kind(
            ConnectorErrorKind.NETWORK,
            message=truncate_error_message(exc),
        )
    return None


def _walk_exception_chain(exc: BaseException) -> list[BaseException]:
    """Return wrapper, cause, context, and DB-driver exceptions once each."""
    pending: list[BaseException] = [exc]
    found: list[BaseException] = []
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        found.append(current)
        for related in (
            getattr(current, "__cause__", None),
            getattr(current, "__context__", None),
            getattr(current, "orig", None),
        ):
            if isinstance(related, BaseException):
                pending.append(related)
    return found


def _is_resource_exhaustion(exc: BaseException) -> bool:
    if getattr(exc, "pgcode", None) == "53100" or getattr(exc, "sqlstate", None) == "53100":
        return True
    resource_errnos = {
        errno.EDQUOT,
        errno.EMFILE,
        errno.ENFILE,
        errno.ENOMEM,
        errno.ENOSPC,
    }
    return isinstance(exc, OSError) and exc.errno in resource_errnos


def _is_runtime_environment_error(exc: BaseException) -> bool:
    if isinstance(exc, FileNotFoundError):
        return True
    message = str(exc).lower()
    return (
        "could not find a suitable tls ca certificate bundle" in message
        or "invalid path" in message
        and "certificate" in message
    )


def classify_http_status_error(
    exc: "httpx.HTTPStatusError",
    *,
    status_400: Optional["ConnectorErrorKind"] = None,
    status_401: Optional["ConnectorErrorKind"] = None,
    status_403: Optional["ConnectorErrorKind"] = None,
    status_404: Optional["ConnectorErrorKind"] = None,
    extra_4xx_overrides: Optional[dict[int, "ConnectorErrorKind"]] = None,
    default_4xx: "ConnectorErrorKind | None" = None,
) -> "ConnectorError":
    """Shared 4xx/5xx -> ConnectorError router for HTTPStatusError.

    Every connector's ``categorize_error`` repeats the same routing
    shape for httpx HTTP errors: 429 with ``Retry-After`` -> rate_limited,
    5xx -> upstream_5xx, fallback -> unknown. The ``status_4xx`` kwargs
    let each connector wire its API-specific 4xx semantics in one line
    (e.g. ``status_400=ConnectorErrorKind.CONFIG_INVALID`` for APIs
    that use 400 for "your query is malformed"). ``extra_4xx_overrides``
    handles less-common codes (422 for Firecrawl, 405/409 for CardDAV).
    Statuses with no explicit mapping fall through to ``UNKNOWN`` so
    the worker treats them as transient.

    Connectors with body-aware 4xx logic (e.g. GitHub's 403
    rate-limit vs permission disambiguation) cannot use the kwarg
    shape and must keep their own routing for those statuses; they
    can still call this helper for the 429/5xx baseline.
    """

    status = exc.response.status_code
    if status == 429:
        return ConnectorError.from_kind(
            ConnectorErrorKind.RATE_LIMITED,
            message=truncate_error_message(exc),
            retry_after=parse_retry_after(exc.response.headers),
        )
    if status >= 500:
        return ConnectorError.from_kind(
            ConnectorErrorKind.UPSTREAM_5XX,
            message=truncate_error_message(exc),
        )
    overrides: dict[int, Optional["ConnectorErrorKind"]] = {
        400: status_400,
        401: status_401,
        403: status_403,
        404: status_404,
    }
    if extra_4xx_overrides:
        for extra_code, extra_kind in extra_4xx_overrides.items():
            overrides[extra_code] = extra_kind
    kind = overrides.get(status)
    if kind is not None:
        return ConnectorError.from_kind(kind, message=truncate_error_message(exc))
    if default_4xx is not None and 400 <= status < 500:
        return ConnectorError.from_kind(default_4xx, message=truncate_error_message(exc))
    return ConnectorError.from_kind(
        ConnectorErrorKind.UNKNOWN,
        message=truncate_error_message(exc),
    )


class ConnectorErrorKind(str, Enum):
    """Stable string identifiers for the unified error taxonomy.

    Stored as plain strings on `connector_configs.last_error_kind`
    so the existing rows from before the enum existed remain
    interpretable. New code should reference the enum members; old
    rows still compare equal via the `str` mixin.
    """

    AUTH_REVOKED = "auth_revoked"
    PERMISSION_DRIFT = "permission_drift"
    CREDENTIALS_CORRUPTED = "credentials_corrupted"
    FOLDER_NOT_FOUND = "folder_not_found"
    SCHEMA_MISMATCH = "schema_mismatch"
    CONFIG_INVALID = "config_invalid"
    RATE_LIMITED = "rate_limited"
    UPSTREAM_5XX = "upstream_5xx"
    NETWORK = "network"
    RESOURCE_EXHAUSTED = "resource_exhausted"
    RUNTIME_ENVIRONMENT = "runtime_environment"
    NOT_IMPLEMENTED = "not_implemented"
    UNKNOWN_CONNECTOR_TYPE = "unknown_connector_type"
    UNKNOWN = "unknown"


# Kinds that should escalate the connector to a permanent error
# state on first occurrence (no retry budget). Anything not in this
# set is transient and subject to the consecutive-failure escalation
# in the worker.
TERMINAL_KINDS: frozenset[ConnectorErrorKind] = frozenset(
    {
        ConnectorErrorKind.AUTH_REVOKED,
        ConnectorErrorKind.PERMISSION_DRIFT,
        ConnectorErrorKind.CREDENTIALS_CORRUPTED,
        ConnectorErrorKind.FOLDER_NOT_FOUND,
        ConnectorErrorKind.SCHEMA_MISMATCH,
        ConnectorErrorKind.CONFIG_INVALID,
        ConnectorErrorKind.RESOURCE_EXHAUSTED,
        ConnectorErrorKind.RUNTIME_ENVIRONMENT,
        ConnectorErrorKind.NOT_IMPLEMENTED,
        ConnectorErrorKind.UNKNOWN_CONNECTOR_TYPE,
    }
)

#: Stored ``last_error_kind`` values a fresh provider sign-in repairs: the
#: provider stopped accepting the login, or the login lost sight of what the
#: connection reads. A sign-in again restarts connections stopped by these and
#: no others; a config or schema problem needs its own fix.
SIGN_IN_FIXABLE_KIND_VALUES: frozenset[str] = frozenset(
    kind.value
    for kind in (
        ConnectorErrorKind.AUTH_REVOKED,
        ConnectorErrorKind.PERMISSION_DRIFT,
        ConnectorErrorKind.CREDENTIALS_CORRUPTED,
        ConnectorErrorKind.FOLDER_NOT_FOUND,
    )
)

#: Stored ``last_error_kind`` values a retry can clear.
TRANSIENT_KIND_VALUES: frozenset[str] = frozenset(
    kind.value for kind in ConnectorErrorKind if kind not in TERMINAL_KINDS
)


@dataclass(frozen=True)
class ConnectorError:
    """Classified error raised from a source operation.

    Frozen so worker code can pass it around without worrying about
    accidental mutation between classification and persistence.

    Field semantics:
    - `kind`: one of `ConnectorErrorKind`. The string value (not the
      enum member) is what lands on `connector_configs.last_error_kind`.
    - `is_terminal`: derived from `TERMINAL_KINDS` by default but can
      be overridden by the caller — for example, an upstream 5xx that
      has happened 5 times in a row gets promoted to terminal by the
      worker even though the kind itself is transient.
    - `message`: short, operator-readable. Capped at 500 chars in the
      default `Source.categorize_error` to keep DB rows bounded.
    - `retry_after`: seconds to wait before the next attempt. Only
      meaningful when `is_terminal=False`. Source-specific: HTTP 429
      handlers fill this from the `Retry-After` header; most other
      sources leave it None and let the worker pick a backoff.
    """

    kind: str = ConnectorErrorKind.UNKNOWN.value
    is_terminal: bool = False
    message: Optional[str] = None
    retry_after: Optional[float] = None

    @classmethod
    def from_kind(
        cls,
        kind: ConnectorErrorKind,
        *,
        message: Optional[str] = None,
        retry_after: Optional[float] = None,
        is_terminal: Optional[bool] = None,
    ) -> "ConnectorError":
        """Build a ConnectorError with `is_terminal` defaulted from `TERMINAL_KINDS`.

        Source implementations should prefer this over the raw constructor
        so they don't have to remember which kinds are terminal — the
        single source of truth is `TERMINAL_KINDS` above.
        """
        terminal = is_terminal if is_terminal is not None else kind in TERMINAL_KINDS
        return cls(
            kind=kind.value,
            is_terminal=terminal,
            message=message,
            retry_after=retry_after,
        )


__all__ = [
    "MAX_ERROR_MESSAGE_LEN",
    "MAX_RETRY_AFTER_SECONDS",
    "SIGN_IN_FIXABLE_KIND_VALUES",
    "TERMINAL_KINDS",
    "TRANSIENT_KIND_VALUES",
    "ConnectorError",
    "ConnectorErrorKind",
    "classify_common_errors",
    "parse_retry_after",
    "redact_secrets",
    "truncate_error_message",
]
