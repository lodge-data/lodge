from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_proposal import RelationshipProposal


T = TypeVar("T", bound="RelationshipReview")


@_attrs_define
class RelationshipReview:
    """
    Attributes:
        proposal_count (int | Unset):  Default: 0.
        proposals (list[RelationshipProposal] | Unset):
        status (None | str | Unset):
        statuses (list[str] | Unset):
    """

    proposal_count: int | Unset = 0
    proposals: list[RelationshipProposal] | Unset = UNSET
    status: None | str | Unset = UNSET
    statuses: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        proposal_count = self.proposal_count

        proposals: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.proposals, Unset):
            proposals = []
            for proposals_item_data in self.proposals:
                proposals_item = proposals_item_data.to_dict()
                proposals.append(proposals_item)

        status: None | str | Unset
        if isinstance(self.status, Unset):
            status = UNSET
        else:
            status = self.status

        statuses: list[str] | Unset = UNSET
        if not isinstance(self.statuses, Unset):
            statuses = self.statuses

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if proposal_count is not UNSET:
            field_dict["proposal_count"] = proposal_count
        if proposals is not UNSET:
            field_dict["proposals"] = proposals
        if status is not UNSET:
            field_dict["status"] = status
        if statuses is not UNSET:
            field_dict["statuses"] = statuses

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_proposal import RelationshipProposal  # noqa: PLC0415

        d = dict(src_dict)
        proposal_count = d.pop("proposal_count", UNSET)

        _proposals = d.pop("proposals", UNSET)
        proposals: list[RelationshipProposal] | Unset = UNSET
        if _proposals is not UNSET:
            proposals = []
            for proposals_item_data in _proposals:
                proposals_item = RelationshipProposal.from_dict(proposals_item_data)

                proposals.append(proposals_item)

        def _parse_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        status = _parse_status(d.pop("status", UNSET))

        statuses = cast(list[str], d.pop("statuses", UNSET))

        relationship_review = cls(
            proposal_count=proposal_count,
            proposals=proposals,
            status=status,
            statuses=statuses,
        )

        relationship_review.additional_properties = d
        return relationship_review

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
