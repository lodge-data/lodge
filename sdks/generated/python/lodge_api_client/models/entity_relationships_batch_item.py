from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_relationship_row import EntityRelationshipRow
    from ..models.relationship_window import RelationshipWindow


T = TypeVar("T", bound="EntityRelationshipsBatchItem")


@_attrs_define
class EntityRelationshipsBatchItem:
    """
    Attributes:
        entity_id (UUID):
        relationships (list[EntityRelationshipRow]): view="summary" rows omit properties and the evidence metadata.
        relationships_window (RelationshipWindow): Mirrors ``RelationshipReadModelWindow.meta()``.
    """

    entity_id: UUID
    relationships: list[EntityRelationshipRow]
    relationships_window: RelationshipWindow
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_id = str(self.entity_id)

        relationships = []
        for relationships_item_data in self.relationships:
            relationships_item = relationships_item_data.to_dict()
            relationships.append(relationships_item)

        relationships_window = self.relationships_window.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
                "relationships": relationships,
                "relationships_window": relationships_window,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_relationship_row import EntityRelationshipRow  # noqa: PLC0415
        from ..models.relationship_window import RelationshipWindow  # noqa: PLC0415

        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        relationships = []
        _relationships = d.pop("relationships")
        for relationships_item_data in _relationships:
            relationships_item = EntityRelationshipRow.from_dict(relationships_item_data)

            relationships.append(relationships_item)

        relationships_window = RelationshipWindow.from_dict(d.pop("relationships_window"))

        entity_relationships_batch_item = cls(
            entity_id=entity_id,
            relationships=relationships,
            relationships_window=relationships_window,
        )

        entity_relationships_batch_item.additional_properties = d
        return entity_relationships_batch_item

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
