from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="RelationshipLineage")


@_attrs_define
class RelationshipLineage:
    """
    Attributes:
        projection_run_id (None | Unset | UUID):
        projector_id (None | str | Unset):
        write_scope (None | str | Unset):
    """

    projection_run_id: None | Unset | UUID = UNSET
    projector_id: None | str | Unset = UNSET
    write_scope: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        projection_run_id: None | str | Unset
        if isinstance(self.projection_run_id, Unset):
            projection_run_id = UNSET
        elif isinstance(self.projection_run_id, UUID):
            projection_run_id = str(self.projection_run_id)
        else:
            projection_run_id = self.projection_run_id

        projector_id: None | str | Unset
        if isinstance(self.projector_id, Unset):
            projector_id = UNSET
        else:
            projector_id = self.projector_id

        write_scope: None | str | Unset
        if isinstance(self.write_scope, Unset):
            write_scope = UNSET
        else:
            write_scope = self.write_scope

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if projection_run_id is not UNSET:
            field_dict["projection_run_id"] = projection_run_id
        if projector_id is not UNSET:
            field_dict["projector_id"] = projector_id
        if write_scope is not UNSET:
            field_dict["write_scope"] = write_scope

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_projection_run_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                projection_run_id_type_0 = UUID(data)

                return projection_run_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        projection_run_id = _parse_projection_run_id(d.pop("projection_run_id", UNSET))

        def _parse_projector_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        projector_id = _parse_projector_id(d.pop("projector_id", UNSET))

        def _parse_write_scope(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        write_scope = _parse_write_scope(d.pop("write_scope", UNSET))

        relationship_lineage = cls(
            projection_run_id=projection_run_id,
            projector_id=projector_id,
            write_scope=write_scope,
        )

        relationship_lineage.additional_properties = d
        return relationship_lineage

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
