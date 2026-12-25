"""Hand recently used read-cache entries to a worker to recompute after their data changed."""

from __future__ import annotations

from sqlmodel import Session


def run_scheduled_read_cache_refresh(session: Session) -> int:
    """Enqueue one refresh job per project that has recently used entries; jobs enqueued.

    The tick only discovers and enqueues work. It also prepares complete card
    context for declared types, including entities no browser has visited. The worker
    decides whether anything is stale, whether the project is quiet and whether the
    host can afford it. A lease per project and branch keeps one job in flight.
    """

    # Imported here: the periodic registry is built while workers boot, before
    # the ontology modules these need are importable.
    from backend.api.ontology.read_cache_refresh import (
        CANDIDATES_PER_RUN,
        candidate_groups,
        rotating_candidates,
    )
    from backend.config import settings
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.asset_graph.assets.entity_brief_refresh import enqueue_due_brief_refreshes
    from backend.modules.ontology.read_cache import refresh_rotation, store
    from backend.workers.read_cache_refresh import lease_scope, refresh_read_cache_project

    if not settings.read_cache_enabled:
        return 0
    limit = settings.read_cache_refresh_projects_per_tick
    window_rotation = refresh_rotation.current_window()
    specs, window = refresh_rotation.recent_specs(
        within_seconds=settings.read_cache_refresh_recent_seconds,
        limit=limit * CANDIDATES_PER_RUN,
        rotation=window_rotation,
    )
    queued = enqueue_due_brief_refreshes(session)
    groups = candidate_groups(specs, limit=len(specs))
    completed = (
        refresh_rotation.completed_groups(window_rotation)
        if window_rotation is not None and window >= 0
        else None
    )
    scopes = {
        lease_scope(str(project_id), str(branch_id) if branch_id else None)
        for project_id, branch_id, _, _ in groups
    }
    pending = [
        group
        for group in groups
        if lease_scope(str(group[0]), str(group[1]) if group[1] else None)
        not in (completed or set())
    ]
    if pending:
        pending_rotation = refresh_rotation.next_rotation(f"pending:{window}") or 0
        start = (pending_rotation * limit) % len(pending)
        pending = pending[start:] + pending[:start]
    accepted: list[str] = []
    for project_id, branch_id, tenant_id, members in pending[:limit]:
        scope = lease_scope(str(project_id), str(branch_id) if branch_id else None)
        if not store.acquire_lease(scope, seconds=600):
            continue
        try:
            member_scope = f"members:{window}:{scope}"
            member_rotation = refresh_rotation.rotation_position(member_scope) or 0
            members = rotating_candidates(
                members, rotation=member_rotation, step=settings.read_cache_refresh_per_project
            )
            with selected_branch_scope(branch_id):
                refresh_read_cache_project.send_with_options(
                    args=(str(project_id), str(branch_id) if branch_id else None, members),
                    tenant_id=tenant_id,
                )
            refresh_rotation.next_rotation(member_scope)
        except Exception:
            if window_rotation is not None and window >= 0 and completed is not None:
                refresh_rotation.mark_completed(window_rotation, accepted)
            store.release_lease(scope)
            raise
        accepted.append(scope)
        queued += 1
    if window_rotation is not None and window >= 0 and completed is not None:
        if refresh_rotation.mark_completed(window_rotation, accepted):
            if scopes <= (completed | set(accepted)):
                refresh_rotation.advance_window(window_rotation)
    return queued


__all__ = ["run_scheduled_read_cache_refresh"]
