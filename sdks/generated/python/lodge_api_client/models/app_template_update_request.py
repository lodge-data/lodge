from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.app_template_update_request_entity_types import AppTemplateUpdateRequestEntityTypes
    from ..models.app_template_update_request_relationship_types import AppTemplateUpdateRequestRelationshipTypes


T = TypeVar("T", bound="AppTemplateUpdateRequest")


@_attrs_define
class AppTemplateUpdateRequest:
    """
    Attributes:
        entity_types (AppTemplateUpdateRequestEntityTypes | Unset): bind, add or skip for each entity type socket new in
            that version.
        relationship_types (AppTemplateUpdateRequestRelationshipTypes | Unset): bind, add or skip for each relationship
            type socket new in that version.
        to_version (int | None | Unset): The version to update to; the latest when omitted.
    """

    entity_types: AppTemplateUpdateRequestEntityTypes | Unset = UNSET
    relationship_types: AppTemplateUpdateRequestRelationshipTypes | Unset = UNSET
    to_version: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_types: dict[str, Any] | Unset = UNSET
        if not isinstance(self.entity_types, Unset):
            entity_types = self.entity_types.to_dict()

        relationship_types: dict[str, Any] | Unset = UNSET
        if not isinstance(self.relationship_types, Unset):
            relationship_types = self.relationship_types.to_dict()

        to_version: int | None | Unset
        if isinstance(self.to_version, Unset):
            to_version = UNSET
        else:
            to_version = self.to_version

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if entity_types is not UNSET:
            field_dict["entity_types"] = entity_types
        if relationship_types is not UNSET:
            field_dict["relationship_types"] = relationship_types
        if to_version is not UNSET:
            field_dict["to_version"] = to_version

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.app_template_update_request_entity_types import AppTemplateUpdateRequestEntityTypes  # noqa: PLC0415
        from ..models.app_template_update_request_relationship_types import AppTemplateUpdateRequestRelationshipTypes  # noqa: PLC0415

        d = dict(src_dict)
        _entity_types = d.pop("entity_types", UNSET)
        entity_types: AppTemplateUpdateRequestEntityTypes | Unset
        if isinstance(_entity_types, Unset):
            entity_types = UNSET
        else:
            entity_types = AppTemplateUpdateRequestEntityTypes.from_dict(_entity_types)

        _relationship_types = d.pop("relationship_types", UNSET)
        relationship_types: AppTemplateUpdateRequestRelationshipTypes | Unset
        if isinstance(_relationship_types, Unset):
            relationship_types = UNSET
        else:
            relationship_types = AppTemplateUpdateRequestRelationshipTypes.from_dict(_relationship_types)

        def _parse_to_version(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        to_version = _parse_to_version(d.pop("to_version", UNSET))

        app_template_update_request = cls(
            entity_types=entity_types,
            relationship_types=relationship_types,
            to_version=to_version,
        )

        app_template_update_request.additional_properties = d
        return app_template_update_request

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
