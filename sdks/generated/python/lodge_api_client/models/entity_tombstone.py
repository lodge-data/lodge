from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_tombstone_detail import EntityTombstoneDetail


T = TypeVar("T", bound="EntityTombstone")


@_attrs_define
class EntityTombstone:
    """``GET /ontology/entities/{entity_id}`` for a deleted entity (HTTP 410).

    Attributes:
        detail (EntityTombstoneDetail): What a deleted entity id answers with.
    """

    detail: EntityTombstoneDetail
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        detail = self.detail.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "detail": detail,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_tombstone_detail import EntityTombstoneDetail  # noqa: PLC0415

        d = dict(src_dict)
        detail = EntityTombstoneDetail.from_dict(d.pop("detail"))

        entity_tombstone = cls(
            detail=detail,
        )

        entity_tombstone.additional_properties = d
        return entity_tombstone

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
