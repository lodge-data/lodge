from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

if TYPE_CHECKING:
    from ..models.entity_merge_history_read import EntityMergeHistoryRead
    from ..models.entity_resolution_decision_read import EntityResolutionDecisionRead


T = TypeVar("T", bound="AcceptedResolutionReview")


@_attrs_define
class AcceptedResolutionReview:
    """
    Attributes:
        decision (EntityResolutionDecisionRead):
        keeper_entity_id (UUID):
        merge_history (EntityMergeHistoryRead):
        retired_entity_id (UUID):
        type_ (Literal['review_result']):
    """

    decision: EntityResolutionDecisionRead
    keeper_entity_id: UUID
    merge_history: EntityMergeHistoryRead
    retired_entity_id: UUID
    type_: Literal["review_result"]

    def to_dict(self) -> dict[str, Any]:
        decision = self.decision.to_dict()

        keeper_entity_id = str(self.keeper_entity_id)

        merge_history = self.merge_history.to_dict()

        retired_entity_id = str(self.retired_entity_id)

        type_ = self.type_

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "decision": decision,
                "keeper_entity_id": keeper_entity_id,
                "merge_history": merge_history,
                "retired_entity_id": retired_entity_id,
                "type": type_,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_merge_history_read import EntityMergeHistoryRead  # noqa: PLC0415
        from ..models.entity_resolution_decision_read import EntityResolutionDecisionRead  # noqa: PLC0415

        d = dict(src_dict)
        decision = EntityResolutionDecisionRead.from_dict(d.pop("decision"))

        keeper_entity_id = UUID(d.pop("keeper_entity_id"))

        merge_history = EntityMergeHistoryRead.from_dict(d.pop("merge_history"))

        retired_entity_id = UUID(d.pop("retired_entity_id"))

        type_ = cast(Literal["review_result"], d.pop("type"))
        if type_ != "review_result":
            raise ValueError(f"type must match const 'review_result', got '{type_}'")

        accepted_resolution_review = cls(
            decision=decision,
            keeper_entity_id=keeper_entity_id,
            merge_history=merge_history,
            retired_entity_id=retired_entity_id,
            type_=type_,
        )

        return accepted_resolution_review
