"""Shared stderr / exception-text redactor for ops wrappers.

L02's WAL-G wrapper and L03's PITR drill verifier both persist
subprocess stderr / exception messages into durable rows that
operators read on the admin dashboard. Both surfaces can carry the
same secret shapes:

- AWS access-key IDs (``AKIA*`` / ``ASIA*``)
- Postgres connection URIs with embedded passwords
  (``postgres://user:pw@host/db``)
- Any process-env value whose name implies secret
  (AWS_SECRET_ACCESS_KEY, AZURE_STORAGE_ACCESS_KEY,
   WALG_LIBSODIUM_KEY, PGPASSWORD, ...)

Centralizing the patterns here keeps both call sites in lock-step:
adding coverage for a new secret shape lights up everywhere at
once instead of drifting per-wrapper.

Layered redaction order matters: regex shape-matches run first
(they're the cheapest), then env-name-based substring scrub picks
up anything else.
"""

from __future__ import annotations

import os
import re

# 8 KB ceiling matches the model's TEXT-column convention. Long
# stack traces would otherwise bloat audit views; operator-side
# logs still hold the full output.
DEFAULT_MAX_BYTES = 8 * 1024

_AWS_KEY_RE = re.compile(r"AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}")
_PG_URI_PASSWORD_RE = re.compile(
    r"(?P<scheme>postgres(?:ql)?(?:\+\w+)?://[^:/@\s]+:)(?P<password>[^@/\s]+)(?P<rest>@)"
)

_SECRET_ENV_VAR_NAME_PATTERNS: tuple[str, ...] = (
    "PASSWORD",
    "SECRET",
    "TOKEN",
    "KEY",
    "CREDENTIALS",
    "PGPASSWORD",
)


def _is_secret_env_name(name: str) -> bool:
    upper = name.upper()
    return any(p in upper for p in _SECRET_ENV_VAR_NAME_PATTERNS)


def redact_text(text: str, *, max_bytes: int = DEFAULT_MAX_BYTES) -> str:
    """Strip credentials out of an arbitrary string before persistence.

    Conservative on purpose — over-redacting is acceptable, leaking
    a password is not. Used both for raw subprocess stderr and for
    Python exception ``str()`` output that may have embedded a
    SQLAlchemy connection URL on engine errors.
    """
    if not text:
        return ""
    redacted = _AWS_KEY_RE.sub("AKIA[REDACTED]", text)
    redacted = _PG_URI_PASSWORD_RE.sub(r"\g<scheme>[REDACTED]\g<rest>", redacted)

    # Substring scrub of secret env values. The 8-char floor stops
    # accidentally matching short placeholder values that share a
    # name shape (a 2-char "ok" KEY=ok wouldn't be a real secret).
    for name, value in os.environ.items():
        if not value or len(value) < 8:
            continue
        if not _is_secret_env_name(name):
            continue
        if value in redacted:
            redacted = redacted.replace(value, f"[REDACTED:{name}]")

    return redacted[:max_bytes]


__all__ = ["DEFAULT_MAX_BYTES", "redact_text"]
