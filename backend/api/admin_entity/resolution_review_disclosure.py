"""A committed review remains successful when its original result is no longer readable."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from backend.api.admin_entity.resolution_serialization import (
    DecisionAcceptRead,
    DecisionSpecializationRead,
    EntityResolutionDecisionRead,
)
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_decision_model_reads,
)
from backend.modules.ontology.identity_resolution.model_result_errors import ModelResultWithheld

ReviewAction = Literal["accept", "reject", "specialize"]


class CommittedResolutionReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["committed_action"]
    decision_id: uuid.UUID
    action: ReviewAction
    results_withheld: Literal[True]


class AcceptedResolutionReview(DecisionAcceptRead):
    model_config = ConfigDict(extra="forbid")
    type: Literal["review_result"]


class RejectedResolutionReview(EntityResolutionDecisionRead):
    model_config = ConfigDict(extra="forbid")
    type: Literal["review_result"]


class SpecializedResolutionReview(DecisionSpecializationRead):
    model_config = ConfigDict(extra="forbid")
    type: Literal["review_result"]


def committed_review_receipt(
    session: Session, decision: EntityResolutionDecision, *, user: AuthUser, action: ReviewAction
) -> CommittedResolutionReview | None:
    """Only the original result-floor refusal can replace a post-commit result DTO."""
    try:
        require_decision_model_reads(session, [decision], user=user)
    except ModelResultWithheld:
        return CommittedResolutionReview(
            type="committed_action", decision_id=decision.id, action=action, results_withheld=True
        )
    return None
