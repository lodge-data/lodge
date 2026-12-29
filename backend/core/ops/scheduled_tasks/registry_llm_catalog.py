"""The LLM model catalog sync, kept out of the central scheduler registry."""

from __future__ import annotations

from backend.config import settings
from backend.core.ops.scheduled_tasks.base import PeriodicTask, resolve_cron


def llm_catalog_tasks() -> list[PeriodicTask]:
    from backend.core.ops.tasks.system.llm_refresh import (
        MODEL_CATALOG_SYNC_TASK,
        run_scheduled_model_catalog_sync,
    )

    return [
        PeriodicTask(
            name=MODEL_CATALOG_SYNC_TASK,
            description=(
                "List every configured provider's models, merge public pricing, "
                "add new models and disable ones the provider no longer offers"
            ),
            cron=resolve_cron("0 */6 * * *", settings.scheduled_llm_refresh_cron),
            handler=run_scheduled_model_catalog_sync,
            enabled=settings.scheduled_llm_refresh_enabled,
            # Network calls to every provider; a worker keeps them off the
            # shared scheduler tick and gives the run progress and cancel.
            runs_on_worker=True,
        ),
    ]


__all__ = ["llm_catalog_tasks"]
