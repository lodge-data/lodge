from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="PackageRequest")


@_attrs_define
class PackageRequest:
    """
    Attributes:
        app_id (UUID):
        additional (list[UUID] | None | Unset):
    """

    app_id: UUID
    additional: list[UUID] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_id = str(self.app_id)

        additional: list[str] | None | Unset
        if isinstance(self.additional, Unset):
            additional = UNSET
        elif isinstance(self.additional, list):
            additional = []
            for additional_type_0_item_data in self.additional:
                additional_type_0_item = str(additional_type_0_item_data)
                additional.append(additional_type_0_item)

        else:
            additional = self.additional

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_id": app_id,
            }
        )
        if additional is not UNSET:
            field_dict["additional"] = additional

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        app_id = UUID(d.pop("app_id"))

        def _parse_additional(data: object) -> list[UUID] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                additional_type_0 = []
                _additional_type_0 = data
                for additional_type_0_item_data in _additional_type_0:
                    additional_type_0_item = UUID(additional_type_0_item_data)

                    additional_type_0.append(additional_type_0_item)

                return additional_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[UUID] | None | Unset, data)

        additional = _parse_additional(d.pop("additional", UNSET))

        package_request = cls(
            app_id=app_id,
            additional=additional,
        )

        package_request.additional_properties = d
        return package_request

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
