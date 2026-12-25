from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.resolved_record_properties import ResolvedRecordProperties


T = TypeVar("T", bound="ResolvedRecord")


@_attrs_define
class ResolvedRecord:
    """
    Attributes:
        canonical_name (None | str):
        entity_type (str):
        id (UUID):
        project_id (UUID):
        properties (ResolvedRecordProperties):
    """

    canonical_name: None | str
    entity_type: str
    id: UUID
    project_id: UUID
    properties: ResolvedRecordProperties
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        canonical_name: None | str
        canonical_name = self.canonical_name

        entity_type = self.entity_type

        id = str(self.id)

        project_id = str(self.project_id)

        properties = self.properties.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "entity_type": entity_type,
                "id": id,
                "project_id": project_id,
                "properties": properties,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.resolved_record_properties import ResolvedRecordProperties  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_canonical_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name"))

        entity_type = d.pop("entity_type")

        id = UUID(d.pop("id"))

        project_id = UUID(d.pop("project_id"))

        properties = ResolvedRecordProperties.from_dict(d.pop("properties"))

        resolved_record = cls(
            canonical_name=canonical_name,
            entity_type=entity_type,
            id=id,
            project_id=project_id,
            properties=properties,
        )

        resolved_record.additional_properties = d
        return resolved_record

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
