"""Whether a person has had the product tour start on its own.

The tour starts automatically once per account. The first project open
claims it with one conditional UPDATE, so two tabs opening at the same time
cannot both start it. Replaying from the profile menu does not touch this.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel
from sqlalchemy import func, update
from sqlmodel import Session, col

from backend.models.access.users import User


class TourClaim(BaseModel):
    """``claimed`` is true only for the call that should start the tour."""

    claimed: bool


def claim_auto_tour(session: Session, *, user_id: uuid.UUID) -> TourClaim:
    """Mark the tour seen and report whether this call was the first.

    A caller with no user row (a service account) never claims it.
    """
    claimed_id = session.execute(
        update(User)
        .where(col(User.id) == user_id, col(User.tour_seen_at).is_(None))
        .values(tour_seen_at=func.now())
        .returning(col(User.id))
    ).scalar_one_or_none()
    return TourClaim(claimed=claimed_id is not None)


__all__ = ["TourClaim", "claim_auto_tour"]
