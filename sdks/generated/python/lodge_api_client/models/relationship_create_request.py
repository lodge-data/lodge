from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.relationship_create_request_properties import RelationshipCreateRequestProperties


T = TypeVar("T", bound="RelationshipCreateRequest")


@_attrs_define
class RelationshipCreateRequest:
    """
    Attributes:
        from_entity_id (UUID):
        project_id (UUID):
        relationship_type (str):
        to_entity_id (UUID):
        properties (RelationshipCreateRequestProperties | Unset):
        valid_from (None | str | Unset):
        valid_to (None | str | Unset):
    """

    from_entity_id: UUID
    project_id: UUID
    relationship_type: str
    to_entity_id: UUID
    properties: RelationshipCreateRequestProperties | Unset = UNSET
    valid_from: None | str | Unset = UNSET
    valid_to: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from_entity_id = str(self.from_entity_id)

        project_id = str(self.project_id)

        relationship_type = self.relationship_type

        to_entity_id = str(self.to_entity_id)

        properties: dict[str, Any] | Unset = UNSET
        if not isinstance(self.properties, Unset):
            properties = self.properties.to_dict()

        valid_from: None | str | Unset
        if isinstance(self.valid_from, Unset):
            valid_from = UNSET
        else:
            valid_from = self.valid_from

        valid_to: None | str | Unset
        if isinstance(self.valid_to, Unset):
            valid_to = UNSET
        else:
            valid_to = self.valid_to

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "from_entity_id": from_entity_id,
                "project_id": project_id,
                "relationship_type": relationship_type,
                "to_entity_id": to_entity_id,
            }
        )
        if properties is not UNSET:
            field_dict["properties"] = properties
        if valid_from is not UNSET:
            field_dict["valid_from"] = valid_from
        if valid_to is not UNSET:
            field_dict["valid_to"] = valid_to

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.relationship_create_request_properties import RelationshipCreateRequestProperties  # noqa: PLC0415

        d = dict(src_dict)
        from_entity_id = UUID(d.pop("from_entity_id"))

        project_id = UUID(d.pop("project_id"))

        relationship_type = d.pop("relationship_type")

        to_entity_id = UUID(d.pop("to_entity_id"))

        _properties = d.pop("properties", UNSET)
        properties: RelationshipCreateRequestProperties | Unset
        if isinstance(_properties, Unset):
            properties = UNSET
        else:
            properties = RelationshipCreateRequestProperties.from_dict(_properties)

        def _parse_valid_from(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        valid_from = _parse_valid_from(d.pop("valid_from", UNSET))

        def _parse_valid_to(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        valid_to = _parse_valid_to(d.pop("valid_to", UNSET))

        relationship_create_request = cls(
            from_entity_id=from_entity_id,
            project_id=project_id,
            relationship_type=relationship_type,
            to_entity_id=to_entity_id,
            properties=properties,
            valid_from=valid_from,
            valid_to=valid_to,
        )

        relationship_create_request.additional_properties = d
        return relationship_create_request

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
