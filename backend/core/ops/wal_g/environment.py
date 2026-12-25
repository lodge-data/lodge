"""Environment and redaction helpers for WAL-G subprocesses."""

from __future__ import annotations

import os

from backend.core.ops._text_redact import redact_text

WALG_BINARY_ENV = "LODGE_WALG_BIN"
DEFAULT_WALG_BINARY = "wal-g"
MAX_ERROR_TEXT = 8 * 1024

PASSTHROUGH_ENV_PREFIXES: tuple[str, ...] = (
    "WALG_",
    "WALE_",
    "AWS_",
    "AZURE_",
    "GOOGLE_",
    "GCLOUD_",
    "PG",
    "PATH",
    "HOME",
    "LANG",
    "LC_",
    "TZ",
)


def redact_stderr(text: str) -> str:
    """Strip credentials out of WAL-G stderr before persistence."""
    return redact_text(text, max_bytes=MAX_ERROR_TEXT)


def binary() -> str:
    return os.environ.get(WALG_BINARY_ENV, DEFAULT_WALG_BINARY)


def walg_env() -> dict[str, str]:
    """Return only the env vars wal-g and its cloud SDKs actually need."""

    def _passthrough(name: str) -> bool:
        return any(
            name == prefix.rstrip("_") or name.startswith(prefix)
            for prefix in PASSTHROUGH_ENV_PREFIXES
        )

    return {name: value for name, value in os.environ.items() if _passthrough(name)}
