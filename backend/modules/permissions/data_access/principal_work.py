"""Queue grant refreshes, one row per transaction, and drop the ones a lease covers."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlmodel import Session


def enqueue_principal_refresh(session: Session, project_id: uuid.UUID) -> None:
    """Recompute everyone's grants in a project that has grant rules.

    The row belongs to this transaction, as the ones ``enqueue_principal_work``
    (migration 0971) inserts do: it waits for no other writer, and no worker can
    finish it before this commits.
    """
    session.execute(
        text(
            "INSERT INTO access_work(tenant_id, project_id, kind, payload) "
            "SELECT p.tenant_id, p.id, 'principal', "
            "jsonb_build_object('writer_xact', pg_current_xact_id()::text) FROM projects p "
            "WHERE p.id = :project AND EXISTS (SELECT 1 FROM access_rules r "
            "WHERE r.project_id = p.id AND r.enabled AND r.kind = 'grant') "
            "ON CONFLICT DO NOTHING"
        ),
        {"project": project_id},
    )


def drop_covered_refreshes(session: Session, ids: Sequence[uuid.UUID]) -> None:
    """Delete queued refreshes that one of the leased `ids` covers.

    Only committed rows are visible here, and the leased refresh reads the
    project after this commits, so it sees what each dropped row was queued for.
    """
    session.execute(
        text(
            "DELETE FROM access_work WHERE id IN ("
            "SELECT later.id FROM access_work kept JOIN access_work later "
            "ON later.project_id = kept.project_id AND later.id <> kept.id "
            "AND coalesce(later.principal_kind, '') = coalesce(kept.principal_kind, '') "
            "AND coalesce(later.target_id, '') = coalesce(kept.target_id, '') "
            "WHERE kept.id = ANY(:ids) AND kept.kind = 'principal' "
            "AND later.kind = 'principal' AND later.status = 'queued' "
            # Two leased together keep the older; every other queued one goes.
            "AND (later.id <> ALL(:ids) "
            "OR (later.created_at, later.id) > (kept.created_at, kept.id)) "
            "FOR UPDATE OF later SKIP LOCKED)"
        ),
        {"ids": list(ids)},
    )


def guest_grants_pending(session: Session, guest_id: str) -> bool:
    """Whether a grant refresh for the guest is still queued or running.

    Callable from a request session, which cannot read ``access_work``: the
    function answers only this boolean, for a guest of the session's tenant.
    """
    return bool(
        session.scalar(
            text("SELECT public.lodge_guest_grants_pending(CAST(:id AS uuid))"), {"id": guest_id}
        )
    )


__all__ = ["drop_covered_refreshes", "enqueue_principal_refresh", "guest_grants_pending"]
