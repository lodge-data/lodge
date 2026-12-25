from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessPersonLink")


@_attrs_define
class AccessPersonLink:
    """The records that represent one person.

    Attributes:
        entity_ids (list[UUID]):
        principal_id (str):
        principal_kind (str):
    """

    entity_ids: list[UUID]
    principal_id: str
    principal_kind: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_ids = []
        for entity_ids_item_data in self.entity_ids:
            entity_ids_item = str(entity_ids_item_data)
            entity_ids.append(entity_ids_item)

        principal_id = self.principal_id

        principal_kind = self.principal_kind

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_ids": entity_ids,
                "principal_id": principal_id,
                "principal_kind": principal_kind,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_ids = []
        _entity_ids = d.pop("entity_ids")
        for entity_ids_item_data in _entity_ids:
            entity_ids_item = UUID(entity_ids_item_data)

            entity_ids.append(entity_ids_item)

        principal_id = d.pop("principal_id")

        principal_kind = d.pop("principal_kind")

        access_person_link = cls(
            entity_ids=entity_ids,
            principal_id=principal_id,
            principal_kind=principal_kind,
        )

        access_person_link.additional_properties = d
        return access_person_link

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
