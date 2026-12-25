"""Registration, token lifecycle, and presence of self-hosted model runners.

A runner token is ``lmr_`` followed by 48 hex characters (192 random bits). It
is returned once, at registration or rotation; Lodge keeps only its SHA-256
digest, so a lost token is replaced by rotating, never recovered. Disabling a
runner refuses its token on the next request.
"""

from __future__ import annotations

import hmac
import uuid
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.security.tokens import generate_plaintext, hash_token
from backend.models.base import utcnow
from backend.models.modeling.runners import ModelComputeRunner

TOKEN_PREFIX = "lmr_"
_TOKEN_RANDOM_BYTES = 24
_TOKEN_LENGTH = len(TOKEN_PREFIX) + 2 * _TOKEN_RANDOM_BYTES
_DISPLAY_PREFIX_LENGTH = 8


class RunnerRegistryError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _issue(runner: ModelComputeRunner) -> str:
    token = generate_plaintext(prefix=TOKEN_PREFIX, random_bytes=_TOKEN_RANDOM_BYTES)
    runner.token_hash = hash_token(token)
    runner.token_prefix = token[:_DISPLAY_PREFIX_LENGTH]
    return token


def register_runner(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    name: str,
    labels: list[str],
    actor_id: uuid.UUID,
) -> tuple[ModelComputeRunner, str]:
    """Create a runner and return it with its one-time token (flushed, not committed)."""

    runner = ModelComputeRunner(
        tenant_id=tenant_id,
        name=name,
        labels=sorted(labels),
        token_hash="",
        token_prefix="",
        created_by=actor_id,
    )
    token = _issue(runner)
    session.add(runner)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise RunnerRegistryError(
            "runner_name_taken", "A runner with this name already exists", status_code=409
        ) from exc
    return runner, token


def tenant_runner_or_none(
    session: Session, *, tenant_id: uuid.UUID | None, runner_id: uuid.UUID
) -> ModelComputeRunner | None:
    runner = session.exec(
        select(ModelComputeRunner)
        .where(ModelComputeRunner.id == runner_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if runner is None or runner.tenant_id != tenant_id:
        return None
    return runner


def disable_runner(runner: ModelComputeRunner) -> None:
    """Refuse the runner's token from now on; idempotent."""

    if runner.enabled:
        runner.enabled = False
        runner.disabled_at = utcnow()


def rotate_runner_token(runner: ModelComputeRunner) -> str:
    """Replace the token; the old one is refused at once.

    Presence restarts with the new token: the runner shows online again only once
    it reports in with it, so "connected" never reflects the refused token.
    """

    if not runner.enabled:
        raise RunnerRegistryError(
            "runner_disabled",
            "A disabled runner cannot be given a new token. Register a new runner.",
            status_code=409,
        )
    runner.last_seen_at = None
    return _issue(runner)


def authenticate_runner_token(session: Session, plaintext: str) -> ModelComputeRunner | None:
    """The enabled runner a bearer token belongs to, or None for any other token.

    Unknown, malformed, and disabled tokens are indistinguishable to the caller.
    """

    if (
        not isinstance(plaintext, str)
        or len(plaintext) != _TOKEN_LENGTH
        or not plaintext.startswith(TOKEN_PREFIX)
    ):
        return None
    digest = hash_token(plaintext)
    runner = session.exec(
        select(ModelComputeRunner).where(col(ModelComputeRunner.token_hash) == digest)
    ).first()
    if runner is None or not hmac.compare_digest(runner.token_hash, digest):
        return None
    if not runner.enabled:
        return None
    return runner


def online_since(now: datetime) -> datetime:
    return now - timedelta(seconds=settings.model_runner_online_window_seconds)


def online_runner_counts(
    session: Session, *, tenant_id: uuid.UUID | None, now: datetime | None = None
) -> Counter[str]:
    """Enabled runners per label that checked in within the online window."""

    since = online_since(now or utcnow())
    runners = session.exec(
        select(ModelComputeRunner).where(
            ModelComputeRunner.tenant_id == tenant_id,
            ModelComputeRunner.enabled,
            col(ModelComputeRunner.last_seen_at) >= since,
        )
    ).all()
    counts: Counter[str] = Counter()
    for runner in runners:
        counts.update(set(runner.labels))
    return counts


__all__ = [
    "TOKEN_PREFIX",
    "RunnerRegistryError",
    "authenticate_runner_token",
    "disable_runner",
    "online_runner_counts",
    "online_since",
    "register_runner",
    "rotate_runner_token",
    "tenant_runner_or_none",
]
