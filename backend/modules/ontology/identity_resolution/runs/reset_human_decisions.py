"""Which resolution decisions a project reset keeps: every person's merge and cannot-link."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    human_decision_sql,
)


class HumanDecisionCountMismatch(RuntimeError):
    """The confirmed discard count is not the number of human decisions now."""

    def __init__(self, *, confirmed: int, current: int) -> None:
        self.confirmed = confirmed
        self.current = current
        super().__init__(
            f"the reset was confirmed to discard {confirmed} human resolution decision(s), "
            f"but the project now has {current}. Nothing was reset. Confirm the current "
            "count to discard them, or omit the confirmation to keep them."
        )


def count_human_decisions(
    session: Session, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID
) -> int:
    """Every person's merge and cannot-link in the project, on Main and every branch.

    The reset deletes decisions across the whole project, so the count it asks
    an operator to confirm covers the same rows.
    """

    return int(
        session.execute(
            text(
                "SELECT count(*) FROM entity_resolution_decisions decision "
                "WHERE decision.project_id = :project_id "
                "AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id "
                f"AND {human_decision_sql('decision')}"
            ),
            {"project_id": project_id, "tenant_id": tenant_id},
        ).scalar_one()
    )


def human_merge_decision_ids(
    session: Session, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID
) -> set[uuid.UUID]:
    return set(
        session.execute(
            text(
                "SELECT decision.id FROM entity_resolution_decisions decision "
                "WHERE decision.project_id = :project_id "
                "AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id "
                f"AND decision.status = '{RESOLUTION_DECISION_ACCEPTED}' "
                f"AND {human_decision_sql('decision')}"
            ),
            {"project_id": project_id, "tenant_id": tenant_id},
        ).scalars()
    )


__all__ = [
    "HumanDecisionCountMismatch",
    "count_human_decisions",
    "human_merge_decision_ids",
]
