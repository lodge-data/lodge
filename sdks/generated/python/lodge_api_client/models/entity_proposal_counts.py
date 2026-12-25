from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityProposalCounts")


@_attrs_define
class EntityProposalCounts:
    """
    Attributes:
        accepted (int):
        manual_asserted (int):
        proposed (int):
        rejected (int):
        superseded (int):
    """

    accepted: int
    manual_asserted: int
    proposed: int
    rejected: int
    superseded: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        accepted = self.accepted

        manual_asserted = self.manual_asserted

        proposed = self.proposed

        rejected = self.rejected

        superseded = self.superseded

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "accepted": accepted,
                "manual_asserted": manual_asserted,
                "proposed": proposed,
                "rejected": rejected,
                "superseded": superseded,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        accepted = d.pop("accepted")

        manual_asserted = d.pop("manual_asserted")

        proposed = d.pop("proposed")

        rejected = d.pop("rejected")

        superseded = d.pop("superseded")

        entity_proposal_counts = cls(
            accepted=accepted,
            manual_asserted=manual_asserted,
            proposed=proposed,
            rejected=rejected,
            superseded=superseded,
        )

        entity_proposal_counts.additional_properties = d
        return entity_proposal_counts

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
