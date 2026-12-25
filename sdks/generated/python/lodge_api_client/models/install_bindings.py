from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.install_bindings_entity_types import InstallBindingsEntityTypes
    from ..models.install_bindings_relationship_types import InstallBindingsRelationshipTypes


T = TypeVar("T", bound="InstallBindings")


@_attrs_define
class InstallBindings:
    """
    Attributes:
        entity_types (InstallBindingsEntityTypes | Unset):
        relationship_types (InstallBindingsRelationshipTypes | Unset):
    """

    entity_types: InstallBindingsEntityTypes | Unset = UNSET
    relationship_types: InstallBindingsRelationshipTypes | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_types: dict[str, Any] | Unset = UNSET
        if not isinstance(self.entity_types, Unset):
            entity_types = self.entity_types.to_dict()

        relationship_types: dict[str, Any] | Unset = UNSET
        if not isinstance(self.relationship_types, Unset):
            relationship_types = self.relationship_types.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if entity_types is not UNSET:
            field_dict["entity_types"] = entity_types
        if relationship_types is not UNSET:
            field_dict["relationship_types"] = relationship_types

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.install_bindings_entity_types import InstallBindingsEntityTypes  # noqa: PLC0415
        from ..models.install_bindings_relationship_types import InstallBindingsRelationshipTypes  # noqa: PLC0415

        d = dict(src_dict)
        _entity_types = d.pop("entity_types", UNSET)
        entity_types: InstallBindingsEntityTypes | Unset
        if isinstance(_entity_types, Unset):
            entity_types = UNSET
        else:
            entity_types = InstallBindingsEntityTypes.from_dict(_entity_types)

        _relationship_types = d.pop("relationship_types", UNSET)
        relationship_types: InstallBindingsRelationshipTypes | Unset
        if isinstance(_relationship_types, Unset):
            relationship_types = UNSET
        else:
            relationship_types = InstallBindingsRelationshipTypes.from_dict(_relationship_types)

        install_bindings = cls(
            entity_types=entity_types,
            relationship_types=relationship_types,
        )

        install_bindings.additional_properties = d
        return install_bindings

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
