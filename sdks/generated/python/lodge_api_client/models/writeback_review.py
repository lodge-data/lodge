from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.writeback_review_scope import WritebackReviewScope
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.writeback_send import WritebackSend
    from ..models.writeback_source import WritebackSource


T = TypeVar("T", bound="WritebackReview")


@_attrs_define
class WritebackReview:
    """
    Attributes:
        scope (WritebackReviewScope):
        can_configure (bool | Unset):  Default: False.
        sends (list[WritebackSend] | Unset):
        sources (list[WritebackSource] | Unset):
    """

    scope: WritebackReviewScope
    can_configure: bool | Unset = False
    sends: list[WritebackSend] | Unset = UNSET
    sources: list[WritebackSource] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        scope = self.scope.value

        can_configure = self.can_configure

        sends: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.sends, Unset):
            sends = []
            for sends_item_data in self.sends:
                sends_item = sends_item_data.to_dict()
                sends.append(sends_item)

        sources: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.sources, Unset):
            sources = []
            for sources_item_data in self.sources:
                sources_item = sources_item_data.to_dict()
                sources.append(sources_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "scope": scope,
            }
        )
        if can_configure is not UNSET:
            field_dict["can_configure"] = can_configure
        if sends is not UNSET:
            field_dict["sends"] = sends
        if sources is not UNSET:
            field_dict["sources"] = sources

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.writeback_send import WritebackSend  # noqa: PLC0415
        from ..models.writeback_source import WritebackSource  # noqa: PLC0415

        d = dict(src_dict)
        scope = WritebackReviewScope(d.pop("scope"))

        can_configure = d.pop("can_configure", UNSET)

        _sends = d.pop("sends", UNSET)
        sends: list[WritebackSend] | Unset = UNSET
        if _sends is not UNSET:
            sends = []
            for sends_item_data in _sends:
                sends_item = WritebackSend.from_dict(sends_item_data)

                sends.append(sends_item)

        _sources = d.pop("sources", UNSET)
        sources: list[WritebackSource] | Unset = UNSET
        if _sources is not UNSET:
            sources = []
            for sources_item_data in _sources:
                sources_item = WritebackSource.from_dict(sources_item_data)

                sources.append(sources_item)

        writeback_review = cls(
            scope=scope,
            can_configure=can_configure,
            sends=sends,
            sources=sources,
        )

        writeback_review.additional_properties = d
        return writeback_review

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
