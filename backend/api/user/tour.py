"""Product-tour state for the signed-in user.

POST /api/users/me/tour/claim
      Marks the automatic tour as seen for the caller's account.
      ``{"tour_seen_at": "<iso>", "claimed": true | false}``; only the
      first call ever returns ``claimed: true``, and the client starts
      the tour only then.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.modules.onboarding.tour import TourClaim, claim_auto_tour

router = APIRouter(prefix="/users/me/tour", tags=["users", "onboarding"])


@router.post("/claim", response_model=TourClaim)
def claim_my_tour(
    user: AuthUser = Depends(get_current_user),
) -> TourClaim:
    user_id = parse_actor(user)
    with get_session() as session:
        claim = claim_auto_tour(session, user_id=user_id)
        session.commit()
        return claim


__all__ = ["router"]
