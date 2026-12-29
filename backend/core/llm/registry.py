"""Compatibility facade for LLM model registry operations."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.llm.registry_catalog import (
    _empty_refresh_counts,
    _merge_counts,
    _mode_from_ai_model_directory_model,
    _provider_allows_mode,
    _refresh_from_ai_model_directory_data,
    _refresh_from_litellm_data,
    _refresh_from_models_dev_data,
    _safe_context,
    _safe_float,
    refresh_from_ai_model_directory,
    refresh_from_litellm,
    refresh_from_models_dev,
    refresh_model_catalog,
)
from backend.core.llm.registry_constants import _INITIAL_REFRESH_LOCK_ID
from backend.core.llm.registry_fetch import (
    _fetch_catalog_json,
    fetch_ai_model_directory,
    fetch_litellm_pricing,
    fetch_models_dev,
)
from backend.core.llm.registry_store import (
    _insert_seed_row,
    apply_seed_supplements,
    bootstrap_seed,
    find_by_provider_and_id,
    list_models,
    model_is_available,
    resolve_credentials_for_model_id,
    upsert_model,
)
from backend.models.pipelines.llm_models import LLMModel

logger = logging.getLogger(__name__)


def needs_initial_refresh(session: Session) -> bool:
    """True if no catalog refresh has ever populated the registry.

    After `bootstrap_seed` runs, every row has `source="builtin"`. A
    successful `refresh_model_catalog` flips rows to `"fetched"`, and
    admin edits flip them to `"manual"`. So we need an initial refresh
    iff no row is in ("fetched", "manual").
    """
    non_builtin = session.exec(
        select(LLMModel).where(LLMModel.source != "builtin").limit(1)
    ).first()
    return non_builtin is None


def kick_initial_refresh_background(session_factory: Any) -> None:
    """Fire a one-shot model catalog refresh in a daemon thread if needed.

    Called from the api lifespan after `bootstrap_seed`. The thread opens
    its own DB session (we can't share sessions across threads) and never
    propagates exceptions — air-gapped labs or a GitHub outage must not
    block api startup, and the curated seed list stays as the fallback.

    Uses a postgres advisory lock so only one worker actually runs the
    refresh: with `uvicorn --workers 4` every worker runs the lifespan
    hook independently, and without the lock all four would fetch the
    JSON and hammer the DB simultaneously. The lock is acquired inside
    the thread and held across the entire refresh, then released.
    """
    import threading

    from backend.config import settings

    # Honor the same opt-out flag used for the weekly scheduled refresh,
    # so an operator disabling one gets both turned off.
    if not settings.scheduled_llm_refresh_enabled:
        return

    # Quick early skip — no sense starting a thread if another worker
    # already completed the refresh on a prior boot. The thread re-checks
    # under the advisory lock for the actual concurrency guarantee.
    with session_factory() as session:
        if not needs_initial_refresh(session):
            return

    def _run() -> None:
        try:
            with session_factory() as session:
                acquired = session.exec(
                    text("SELECT pg_try_advisory_lock(:lock_id)").bindparams(
                        lock_id=_INITIAL_REFRESH_LOCK_ID
                    )
                ).scalar()
                if not acquired:
                    logger.info(
                        "Initial model catalog refresh skipped: another worker holds the lock"
                    )
                    return
                try:
                    # Re-check under the lock: another worker may have
                    # finished the refresh between our early skip and now.
                    if not needs_initial_refresh(session):
                        return
                    counts = refresh_model_catalog(session)
                    logger.info("Initial model catalog refresh on first boot: %s", counts)
                finally:
                    session.exec(
                        text("SELECT pg_advisory_unlock(:lock_id)").bindparams(
                            lock_id=_INITIAL_REFRESH_LOCK_ID
                        )
                    )
        except Exception:
            logger.exception(
                "Initial model catalog refresh failed; keeping the curated seed list. "
                "Admins can retry manually via the Models page."
            )

    thread = threading.Thread(target=_run, name="llm-initial-refresh", daemon=True)
    thread.start()


__all__ = [
    "apply_seed_supplements",
    "bootstrap_seed",
    "fetch_ai_model_directory",
    "fetch_litellm_pricing",
    "fetch_models_dev",
    "find_by_provider_and_id",
    "kick_initial_refresh_background",
    "list_models",
    "model_is_available",
    "needs_initial_refresh",
    "refresh_from_ai_model_directory",
    "refresh_from_litellm",
    "refresh_from_models_dev",
    "refresh_model_catalog",
    "resolve_credentials_for_model_id",
    "upsert_model",
    "_empty_refresh_counts",
    "_fetch_catalog_json",
    "_insert_seed_row",
    "_merge_counts",
    "_mode_from_ai_model_directory_model",
    "_provider_allows_mode",
    "_refresh_from_ai_model_directory_data",
    "_refresh_from_litellm_data",
    "_refresh_from_models_dev_data",
    "_safe_context",
    "_safe_float",
]
