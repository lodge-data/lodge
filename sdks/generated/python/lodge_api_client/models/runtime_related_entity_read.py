from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.runtime_related_entity_read_relationship_properties import (
        RuntimeRelatedEntityReadRelationshipProperties,
    )


T = TypeVar("T", bound="RuntimeRelatedEntityRead")


@_attrs_define
class RuntimeRelatedEntityRead:
    """
    Attributes:
        canonical_name (None | str):
        direction (str):
        entity_id (UUID):
        entity_stratum (str):
        entity_type (str):
        entity_type_display_name (str):
        relationship_id (UUID):
        relationship_type (str):
        avatar_url (None | str | Unset):
        entity_type_icon (None | str | Unset):
        relationship_properties (RuntimeRelatedEntityReadRelationshipProperties | Unset):
    """

    canonical_name: None | str
    direction: str
    entity_id: UUID
    entity_stratum: str
    entity_type: str
    entity_type_display_name: str
    relationship_id: UUID
    relationship_type: str
    avatar_url: None | str | Unset = UNSET
    entity_type_icon: None | str | Unset = UNSET
    relationship_properties: RuntimeRelatedEntityReadRelationshipProperties | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        canonical_name: None | str
        canonical_name = self.canonical_name

        direction = self.direction

        entity_id = str(self.entity_id)

        entity_stratum = self.entity_stratum

        entity_type = self.entity_type

        entity_type_display_name = self.entity_type_display_name

        relationship_id = str(self.relationship_id)

        relationship_type = self.relationship_type

        avatar_url: None | str | Unset
        if isinstance(self.avatar_url, Unset):
            avatar_url = UNSET
        else:
            avatar_url = self.avatar_url

        entity_type_icon: None | str | Unset
        if isinstance(self.entity_type_icon, Unset):
            entity_type_icon = UNSET
        else:
            entity_type_icon = self.entity_type_icon

        relationship_properties: dict[str, Any] | Unset = UNSET
        if not isinstance(self.relationship_properties, Unset):
            relationship_properties = self.relationship_properties.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "direction": direction,
                "entity_id": entity_id,
                "entity_stratum": entity_stratum,
                "entity_type": entity_type,
                "entity_type_display_name": entity_type_display_name,
                "relationship_id": relationship_id,
                "relationship_type": relationship_type,
            }
        )
        if avatar_url is not UNSET:
            field_dict["avatar_url"] = avatar_url
        if entity_type_icon is not UNSET:
            field_dict["entity_type_icon"] = entity_type_icon
        if relationship_properties is not UNSET:
            field_dict["relationship_properties"] = relationship_properties

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.runtime_related_entity_read_relationship_properties import (
            RuntimeRelatedEntityReadRelationshipProperties,  # noqa: PLC0415
        )

        d = dict(src_dict)

        def _parse_canonical_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name"))

        direction = d.pop("direction")

        entity_id = UUID(d.pop("entity_id"))

        entity_stratum = d.pop("entity_stratum")

        entity_type = d.pop("entity_type")

        entity_type_display_name = d.pop("entity_type_display_name")

        relationship_id = UUID(d.pop("relationship_id"))

        relationship_type = d.pop("relationship_type")

        def _parse_avatar_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        avatar_url = _parse_avatar_url(d.pop("avatar_url", UNSET))

        def _parse_entity_type_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        entity_type_icon = _parse_entity_type_icon(d.pop("entity_type_icon", UNSET))

        _relationship_properties = d.pop("relationship_properties", UNSET)
        relationship_properties: RuntimeRelatedEntityReadRelationshipProperties | Unset
        if isinstance(_relationship_properties, Unset):
            relationship_properties = UNSET
        else:
            relationship_properties = RuntimeRelatedEntityReadRelationshipProperties.from_dict(_relationship_properties)

        runtime_related_entity_read = cls(
            canonical_name=canonical_name,
            direction=direction,
            entity_id=entity_id,
            entity_stratum=entity_stratum,
            entity_type=entity_type,
            entity_type_display_name=entity_type_display_name,
            relationship_id=relationship_id,
            relationship_type=relationship_type,
            avatar_url=avatar_url,
            entity_type_icon=entity_type_icon,
            relationship_properties=relationship_properties,
        )

        runtime_related_entity_read.additional_properties = d
        return runtime_related_entity_read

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
