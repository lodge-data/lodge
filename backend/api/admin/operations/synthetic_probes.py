"""Admin endpoint for synthetic probe results.

Read-only listing for the disaster-recovery dashboard so operators
see the time-series shape of probe outcomes per critical path.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlmodel import select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.operations.synthetic_probe_results import (
    SyntheticProbeResult,
    SyntheticProbeResultRead,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/synthetic-probes", tags=["admin", "synthetic-probes"])


class SyntheticProbesResponse(BaseModel):
    results: list[SyntheticProbeResultRead]


@router.get("", response_model=SyntheticProbesResponse)
def list_synthetic_probe_results(
    _admin: AuthUser = Depends(require_system_admin),
    limit: int = Query(default=200, ge=1, le=1000),
) -> SyntheticProbesResponse:
    """Most-recent-first listing of probe-result rows.

    Capped at 1000 rows so a long-running deployment can't blow
    up the response. Operators wanting historical analysis run
    SQL directly against ``synthetic_probe_results``.
    """
    with get_session() as session:
        rows = session.scalars(
            select(SyntheticProbeResult)
            .order_by(SyntheticProbeResult.started_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        ).all()
        return SyntheticProbesResponse(
            results=[SyntheticProbeResultRead.model_validate(r) for r in rows],
        )


__all__ = ["router"]
