from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="PlatformModelBind")


@_attrs_define
class PlatformModelBind:
    """
    Attributes:
        serving_profile_id (UUID):
        make_default_encoder (bool | Unset):  Default: False.
        name (None | str | Unset):
    """

    serving_profile_id: UUID
    make_default_encoder: bool | Unset = False
    name: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        serving_profile_id = str(self.serving_profile_id)

        make_default_encoder = self.make_default_encoder

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "serving_profile_id": serving_profile_id,
            }
        )
        if make_default_encoder is not UNSET:
            field_dict["make_default_encoder"] = make_default_encoder
        if name is not UNSET:
            field_dict["name"] = name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        serving_profile_id = UUID(d.pop("serving_profile_id"))

        make_default_encoder = d.pop("make_default_encoder", UNSET)

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        platform_model_bind = cls(
            serving_profile_id=serving_profile_id,
            make_default_encoder=make_default_encoder,
            name=name,
        )

        platform_model_bind.additional_properties = d
        return platform_model_bind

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
