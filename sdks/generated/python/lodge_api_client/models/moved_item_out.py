from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="MovedItemOut")


@_attrs_define
class MovedItemOut:
    """
    Attributes:
        from_folder_id (UUID):
        id (UUID):
        type_ (str):
    """

    from_folder_id: UUID
    id: UUID
    type_: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from_folder_id = str(self.from_folder_id)

        id = str(self.id)

        type_ = self.type_

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "from_folder_id": from_folder_id,
                "id": id,
                "type": type_,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        from_folder_id = UUID(d.pop("from_folder_id"))

        id = UUID(d.pop("id"))

        type_ = d.pop("type")

        moved_item_out = cls(
            from_folder_id=from_folder_id,
            id=id,
            type_=type_,
        )

        moved_item_out.additional_properties = d
        return moved_item_out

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
