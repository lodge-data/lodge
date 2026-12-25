from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="RetractedLink")


@_attrs_define
class RetractedLink:
    """
    Attributes:
        competing_target_ids (list[UUID]): The source's other linked or proposed targets of this link type.
        decision_id (UUID):
        relationship_ids (list[UUID]):
        source_entity_id (UUID):
        source_name (None | str):
        target_entity_id (UUID):
        target_name (None | str):
    """

    competing_target_ids: list[UUID]
    decision_id: UUID
    relationship_ids: list[UUID]
    source_entity_id: UUID
    source_name: None | str
    target_entity_id: UUID
    target_name: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        competing_target_ids = []
        for competing_target_ids_item_data in self.competing_target_ids:
            competing_target_ids_item = str(competing_target_ids_item_data)
            competing_target_ids.append(competing_target_ids_item)

        decision_id = str(self.decision_id)

        relationship_ids = []
        for relationship_ids_item_data in self.relationship_ids:
            relationship_ids_item = str(relationship_ids_item_data)
            relationship_ids.append(relationship_ids_item)

        source_entity_id = str(self.source_entity_id)

        source_name: None | str
        source_name = self.source_name

        target_entity_id = str(self.target_entity_id)

        target_name: None | str
        target_name = self.target_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "competing_target_ids": competing_target_ids,
                "decision_id": decision_id,
                "relationship_ids": relationship_ids,
                "source_entity_id": source_entity_id,
                "source_name": source_name,
                "target_entity_id": target_entity_id,
                "target_name": target_name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        competing_target_ids = []
        _competing_target_ids = d.pop("competing_target_ids")
        for competing_target_ids_item_data in _competing_target_ids:
            competing_target_ids_item = UUID(competing_target_ids_item_data)

            competing_target_ids.append(competing_target_ids_item)

        decision_id = UUID(d.pop("decision_id"))

        relationship_ids = []
        _relationship_ids = d.pop("relationship_ids")
        for relationship_ids_item_data in _relationship_ids:
            relationship_ids_item = UUID(relationship_ids_item_data)

            relationship_ids.append(relationship_ids_item)

        source_entity_id = UUID(d.pop("source_entity_id"))

        def _parse_source_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        source_name = _parse_source_name(d.pop("source_name"))

        target_entity_id = UUID(d.pop("target_entity_id"))

        def _parse_target_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        target_name = _parse_target_name(d.pop("target_name"))

        retracted_link = cls(
            competing_target_ids=competing_target_ids,
            decision_id=decision_id,
            relationship_ids=relationship_ids,
            source_entity_id=source_entity_id,
            source_name=source_name,
            target_entity_id=target_entity_id,
            target_name=target_name,
        )

        retracted_link.additional_properties = d
        return retracted_link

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
