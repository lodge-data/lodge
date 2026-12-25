"""Short-transaction persistence for streamed resolution decisions."""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

from sqlmodel import Session

from backend.config import settings
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_streamed_candidate_decisions,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.runs.progress import SessionFactory

logger = logging.getLogger(__name__)


def write_streamed_decisions(
    session: Session,
    *,
    durable_session_factory: SessionFactory | None,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    actor_id: uuid.UUID | None,
    stage_timings: dict[str, float],
) -> int:
    """Persist one terminal batch, committing it separately when configured."""

    if durable_session_factory is None:
        return _write_streamed_candidate_decisions(
            session,
            run=run,
            candidates=candidates,
            actor_id=actor_id,
            stage_timings=stage_timings,
        )

    batch_size = settings.resolution_decision_write_batch_size
    batch_count = (len(candidates) + batch_size - 1) // batch_size
    if batch_count > 1:
        logger.info(
            "persisting %d streamed resolution decisions in %d durable batches "
            "(batch_size=%d, run=%s)",
            len(candidates),
            batch_count,
            batch_size,
            run.id,
        )
    written = 0
    for start in range(0, len(candidates), batch_size):
        batch = candidates[start : start + batch_size]
        with durable_session_factory() as durable_session:
            written += _write_streamed_candidate_decisions(
                durable_session,
                run=run,
                candidates=batch,
                actor_id=actor_id,
                stage_timings=stage_timings,
            )
            durable_session.commit()
    return written


__all__ = ["write_streamed_decisions"]
