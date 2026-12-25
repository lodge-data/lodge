"""Keep the read cache's bookkeeping bounded: the change log and the Redis byte counter."""

from __future__ import annotations

from sqlmodel import Session


def run_scheduled_read_cache_log_compaction(session: Session) -> int:
    """Compact the data-version logs and reconcile the response cache's byte counter.

    Returns how many projects' log rows were replaced. Entries expire by TTL
    without telling the counter, so the sweep re-measures what Redis holds.
    """

    # Imported here: the periodic registry is built while workers boot, before
    # the ontology modules these need are importable.
    from sqlalchemy import text

    from backend.config import settings
    from backend.modules.ontology.read_cache import store
    from backend.modules.ontology.read_cache.change_log import compact_change_log

    if not settings.read_cache_enabled:
        return 0
    compacted = compact_change_log(session, threshold=settings.read_cache_log_compact_rows)
    # The hosted-app read journal, per project and input (migration 0907).
    compacted += int(
        session.execute(
            text("SELECT public.lodge_compact_public_app_read_inputs(:threshold)"),
            {"threshold": settings.read_cache_log_compact_rows},
        ).scalar_one()
    )
    session.commit()
    store.reconcile()
    return compacted


__all__ = ["run_scheduled_read_cache_log_compaction"]
