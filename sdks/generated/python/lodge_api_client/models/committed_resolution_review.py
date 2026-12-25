from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..models.committed_resolution_review_action import CommittedResolutionReviewAction

T = TypeVar("T", bound="CommittedResolutionReview")


@_attrs_define
class CommittedResolutionReview:
    """
    Attributes:
        action (CommittedResolutionReviewAction):
        decision_id (UUID):
        results_withheld (bool):
        type_ (Literal['committed_action']):
    """

    action: CommittedResolutionReviewAction
    decision_id: UUID
    results_withheld: bool
    type_: Literal["committed_action"]

    def to_dict(self) -> dict[str, Any]:
        action = self.action.value

        decision_id = str(self.decision_id)

        results_withheld = self.results_withheld

        type_ = self.type_

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "action": action,
                "decision_id": decision_id,
                "results_withheld": results_withheld,
                "type": type_,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        action = CommittedResolutionReviewAction(d.pop("action"))

        decision_id = UUID(d.pop("decision_id"))

        results_withheld = d.pop("results_withheld")

        type_ = cast(Literal["committed_action"], d.pop("type"))
        if type_ != "committed_action":
            raise ValueError(f"type must match const 'committed_action', got '{type_}'")

        committed_resolution_review = cls(
            action=action,
            decision_id=decision_id,
            results_withheld=results_withheld,
            type_=type_,
        )

        return committed_resolution_review
