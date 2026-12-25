from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="RelationshipReviewSummary")


@_attrs_define
class RelationshipReviewSummary:
    """
    Attributes:
        proposal_count (int | Unset):  Default: 0.
        statuses (list[str] | Unset):
    """

    proposal_count: int | Unset = 0
    statuses: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        proposal_count = self.proposal_count

        statuses: list[str] | Unset = UNSET
        if not isinstance(self.statuses, Unset):
            statuses = self.statuses

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if proposal_count is not UNSET:
            field_dict["proposal_count"] = proposal_count
        if statuses is not UNSET:
            field_dict["statuses"] = statuses

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        proposal_count = d.pop("proposal_count", UNSET)

        statuses = cast(list[str], d.pop("statuses", UNSET))

        relationship_review_summary = cls(
            proposal_count=proposal_count,
            statuses=statuses,
        )

        relationship_review_summary.additional_properties = d
        return relationship_review_summary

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
