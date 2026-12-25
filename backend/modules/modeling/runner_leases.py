"""The claim a runner holds on a self-hosted run, kept in the run's provider state.

``provider_state["runner"]`` records which runner claimed the run, the SHA-256
of the lease token it was given, when the lease expires, the outputs it has
uploaded, and (once it completes) the outcome it reported. Every runner request
is checked against this record under the run's row lock.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any

from backend.config import settings
from backend.models.modeling.lifecycle import ModelRun

RUNNER_KEY = "runner"


def runner_state(run: ModelRun) -> dict[str, Any]:
    state = (run.provider_state or {}).get(RUNNER_KEY)
    return dict(state) if isinstance(state, dict) else {}


def set_runner_state(run: ModelRun, state: dict[str, Any]) -> None:
    run.provider_state = {**(run.provider_state or {}), RUNNER_KEY: state}


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_lease(now: datetime) -> tuple[str, str, datetime]:
    """A fresh lease token, its digest, and its expiry."""

    token = secrets.token_hex(16)
    return token, _digest(token), now + timedelta(seconds=settings.model_runner_lease_seconds)


def renewed_expiry(now: datetime) -> datetime:
    return now + timedelta(seconds=settings.model_runner_lease_seconds)


def holds_lease(state: dict[str, Any], runner_id: Any, token: str) -> bool:
    stored = state.get("lease_token_sha256")
    return (
        bool(state)
        and str(state.get("runner_id")) == str(runner_id)
        and isinstance(stored, str)
        and hmac.compare_digest(stored, _digest(token))
    )


def lease_expired(state: dict[str, Any], now: datetime) -> bool:
    expires = state.get("lease_expires_at")
    return not isinstance(expires, str) or datetime.fromisoformat(expires) < now


__all__ = [
    "RUNNER_KEY",
    "holds_lease",
    "lease_expired",
    "new_lease",
    "renewed_expiry",
    "runner_state",
    "set_runner_state",
]
