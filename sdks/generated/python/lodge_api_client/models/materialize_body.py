from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="MaterializeBody")


@_attrs_define
class MaterializeBody:
    """
    Attributes:
        allow_stale_schema (bool | Unset):  Default: False.
        force_rebuild (bool | Unset):  Default: False.
        include_inferred_relationships (bool | Unset):  Default: False.
        relationship_refresh (bool | Unset):  Default: False.
    """

    allow_stale_schema: bool | Unset = False
    force_rebuild: bool | Unset = False
    include_inferred_relationships: bool | Unset = False
    relationship_refresh: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        allow_stale_schema = self.allow_stale_schema

        force_rebuild = self.force_rebuild

        include_inferred_relationships = self.include_inferred_relationships

        relationship_refresh = self.relationship_refresh

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if allow_stale_schema is not UNSET:
            field_dict["allow_stale_schema"] = allow_stale_schema
        if force_rebuild is not UNSET:
            field_dict["force_rebuild"] = force_rebuild
        if include_inferred_relationships is not UNSET:
            field_dict["include_inferred_relationships"] = include_inferred_relationships
        if relationship_refresh is not UNSET:
            field_dict["relationship_refresh"] = relationship_refresh

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        allow_stale_schema = d.pop("allow_stale_schema", UNSET)

        force_rebuild = d.pop("force_rebuild", UNSET)

        include_inferred_relationships = d.pop("include_inferred_relationships", UNSET)

        relationship_refresh = d.pop("relationship_refresh", UNSET)

        materialize_body = cls(
            allow_stale_schema=allow_stale_schema,
            force_rebuild=force_rebuild,
            include_inferred_relationships=include_inferred_relationships,
            relationship_refresh=relationship_refresh,
        )

        materialize_body.additional_properties = d
        return materialize_body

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
