from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_change_input_source import AccessChangeInputSource


T = TypeVar("T", bound="AccessChangeInput")


@_attrs_define
class AccessChangeInput:
    """What approving the change also approves for one data-reading rule.

    Attributes:
        message (str):
        name (str):
        rule (str):
        sources (list[AccessChangeInputSource]):
    """

    message: str
    name: str
    rule: str
    sources: list[AccessChangeInputSource]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        message = self.message

        name = self.name

        rule = self.rule

        sources = []
        for sources_item_data in self.sources:
            sources_item = sources_item_data.to_dict()
            sources.append(sources_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "message": message,
                "name": name,
                "rule": rule,
                "sources": sources,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change_input_source import AccessChangeInputSource  # noqa: PLC0415

        d = dict(src_dict)
        message = d.pop("message")

        name = d.pop("name")

        rule = d.pop("rule")

        sources = []
        _sources = d.pop("sources")
        for sources_item_data in _sources:
            sources_item = AccessChangeInputSource.from_dict(sources_item_data)

            sources.append(sources_item)

        access_change_input = cls(
            message=message,
            name=name,
            rule=rule,
            sources=sources,
        )

        access_change_input.additional_properties = d
        return access_change_input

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
