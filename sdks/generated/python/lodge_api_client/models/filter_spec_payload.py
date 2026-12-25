from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.filter_spec_payload_spec import FilterSpecPayloadSpec


T = TypeVar("T", bound="FilterSpecPayload")


@_attrs_define
class FilterSpecPayload:
    """POST body for compiling a structured filter spec into a transform.

    Attributes:
        display_name (str):
        spec (FilterSpecPayloadSpec):
        description (None | str | Unset):
    """

    display_name: str
    spec: FilterSpecPayloadSpec
    description: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        spec = self.spec.to_dict()

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "spec": spec,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.filter_spec_payload_spec import FilterSpecPayloadSpec  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        spec = FilterSpecPayloadSpec.from_dict(d.pop("spec"))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        filter_spec_payload = cls(
            display_name=display_name,
            spec=spec,
            description=description,
        )

        filter_spec_payload.additional_properties = d
        return filter_spec_payload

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
