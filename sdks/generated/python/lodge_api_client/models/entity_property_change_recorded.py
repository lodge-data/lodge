from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_property_change_recorded_source_writeback_item import (
        EntityPropertyChangeRecordedSourceWritebackItem,
    )


T = TypeVar("T", bound="EntityPropertyChangeRecorded")


@_attrs_define
class EntityPropertyChangeRecorded:
    """
    Attributes:
        entity_id (UUID):
        made_temporal (bool): True when this call made the property time-varying on its type.
        observation_id (UUID):
        previous_observation_id (UUID):
        property_name (str):
        source_writeback (list[EntityPropertyChangeRecordedSourceWritebackItem] | Unset): What happened to the source
            cells the value came from: one item per mapping, with status written, overwritten, unchanged, or not_written and
            the reason.
    """

    entity_id: UUID
    made_temporal: bool
    observation_id: UUID
    previous_observation_id: UUID
    property_name: str
    source_writeback: list[EntityPropertyChangeRecordedSourceWritebackItem] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_id = str(self.entity_id)

        made_temporal = self.made_temporal

        observation_id = str(self.observation_id)

        previous_observation_id = str(self.previous_observation_id)

        property_name = self.property_name

        source_writeback: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.source_writeback, Unset):
            source_writeback = []
            for source_writeback_item_data in self.source_writeback:
                source_writeback_item = source_writeback_item_data.to_dict()
                source_writeback.append(source_writeback_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
                "made_temporal": made_temporal,
                "observation_id": observation_id,
                "previous_observation_id": previous_observation_id,
                "property_name": property_name,
            }
        )
        if source_writeback is not UNSET:
            field_dict["source_writeback"] = source_writeback

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_property_change_recorded_source_writeback_item import (
            EntityPropertyChangeRecordedSourceWritebackItem,  # noqa: PLC0415
        )

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        made_temporal = d.pop("made_temporal")

        observation_id = UUID(d.pop("observation_id"))

        previous_observation_id = UUID(d.pop("previous_observation_id"))

        property_name = d.pop("property_name")

        _source_writeback = d.pop("source_writeback", UNSET)
        source_writeback: list[EntityPropertyChangeRecordedSourceWritebackItem] | Unset = UNSET
        if _source_writeback is not UNSET:
            source_writeback = []
            for source_writeback_item_data in _source_writeback:
                source_writeback_item = EntityPropertyChangeRecordedSourceWritebackItem.from_dict(
                    source_writeback_item_data
                )

                source_writeback.append(source_writeback_item)

        entity_property_change_recorded = cls(
            entity_id=entity_id,
            made_temporal=made_temporal,
            observation_id=observation_id,
            previous_observation_id=previous_observation_id,
            property_name=property_name,
            source_writeback=source_writeback,
        )

        entity_property_change_recorded.additional_properties = d
        return entity_property_change_recorded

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
