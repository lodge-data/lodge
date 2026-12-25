from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ViewerKey")


@_attrs_define
class ViewerKey:
    """
    Attributes:
        dimension (str):
        dimension_name (str):
        kind (str):
        name (None | str | Unset):
        value (None | str | Unset):
        whole_dimension (bool | Unset):  Default: False.
    """

    dimension: str
    dimension_name: str
    kind: str
    name: None | str | Unset = UNSET
    value: None | str | Unset = UNSET
    whole_dimension: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        dimension = self.dimension

        dimension_name = self.dimension_name

        kind = self.kind

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        value: None | str | Unset
        if isinstance(self.value, Unset):
            value = UNSET
        else:
            value = self.value

        whole_dimension = self.whole_dimension

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "dimension": dimension,
                "dimension_name": dimension_name,
                "kind": kind,
            }
        )
        if name is not UNSET:
            field_dict["name"] = name
        if value is not UNSET:
            field_dict["value"] = value
        if whole_dimension is not UNSET:
            field_dict["whole_dimension"] = whole_dimension

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        dimension = d.pop("dimension")

        dimension_name = d.pop("dimension_name")

        kind = d.pop("kind")

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_value(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        value = _parse_value(d.pop("value", UNSET))

        whole_dimension = d.pop("whole_dimension", UNSET)

        viewer_key = cls(
            dimension=dimension,
            dimension_name=dimension_name,
            kind=kind,
            name=name,
            value=value,
            whole_dimension=whole_dimension,
        )

        viewer_key.additional_properties = d
        return viewer_key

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
