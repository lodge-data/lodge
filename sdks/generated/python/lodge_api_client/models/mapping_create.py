from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.mapping_create_mapping_config import MappingCreateMappingConfig


T = TypeVar("T", bound="MappingCreate")


@_attrs_define
class MappingCreate:
    """
    Attributes:
        datatable_id (UUID):
        mapping_config (MappingCreateMappingConfig):
    """

    datatable_id: UUID
    mapping_config: MappingCreateMappingConfig
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        datatable_id = str(self.datatable_id)

        mapping_config = self.mapping_config.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "datatable_id": datatable_id,
                "mapping_config": mapping_config,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.mapping_create_mapping_config import MappingCreateMappingConfig  # noqa: PLC0415

        d = dict(src_dict)
        datatable_id = UUID(d.pop("datatable_id"))

        mapping_config = MappingCreateMappingConfig.from_dict(d.pop("mapping_config"))

        mapping_create = cls(
            datatable_id=datatable_id,
            mapping_config=mapping_config,
        )

        mapping_create.additional_properties = d
        return mapping_create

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
