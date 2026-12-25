from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

if TYPE_CHECKING:
    from ..models.entity_resolution_decision_read import EntityResolutionDecisionRead


T = TypeVar("T", bound="LinkedResolutionReview")


@_attrs_define
class LinkedResolutionReview:
    """An accepted cross-project match: a link, not a merge.

    Attributes:
        decision (EntityResolutionDecisionRead):
        from_entity_id (UUID):
        relationship_id (UUID):
        relationship_type (str):
        to_entity_id (UUID):
        type_ (Literal['link_result']):
    """

    decision: EntityResolutionDecisionRead
    from_entity_id: UUID
    relationship_id: UUID
    relationship_type: str
    to_entity_id: UUID
    type_: Literal["link_result"]

    def to_dict(self) -> dict[str, Any]:
        decision = self.decision.to_dict()

        from_entity_id = str(self.from_entity_id)

        relationship_id = str(self.relationship_id)

        relationship_type = self.relationship_type

        to_entity_id = str(self.to_entity_id)

        type_ = self.type_

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "decision": decision,
                "from_entity_id": from_entity_id,
                "relationship_id": relationship_id,
                "relationship_type": relationship_type,
                "to_entity_id": to_entity_id,
                "type": type_,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_decision_read import EntityResolutionDecisionRead  # noqa: PLC0415

        d = dict(src_dict)
        decision = EntityResolutionDecisionRead.from_dict(d.pop("decision"))

        from_entity_id = UUID(d.pop("from_entity_id"))

        relationship_id = UUID(d.pop("relationship_id"))

        relationship_type = d.pop("relationship_type")

        to_entity_id = UUID(d.pop("to_entity_id"))

        type_ = cast(Literal["link_result"], d.pop("type"))
        if type_ != "link_result":
            raise ValueError(f"type must match const 'link_result', got '{type_}'")

        linked_resolution_review = cls(
            decision=decision,
            from_entity_id=from_entity_id,
            relationship_id=relationship_id,
            relationship_type=relationship_type,
            to_entity_id=to_entity_id,
            type_=type_,
        )

        return linked_resolution_review
