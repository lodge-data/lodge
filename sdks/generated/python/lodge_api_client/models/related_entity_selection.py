from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="RelatedEntitySelection")


@_attrs_define
class RelatedEntitySelection:
    """An explicit related cohort; an empty selection matches nothing.

    Attributes:
        entity_ids (list[UUID]):
    """

    entity_ids: list[UUID]

    def to_dict(self) -> dict[str, Any]:
        entity_ids = []
        for entity_ids_item_data in self.entity_ids:
            entity_ids_item = str(entity_ids_item_data)
            entity_ids.append(entity_ids_item)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "entity_ids": entity_ids,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_ids = []
        _entity_ids = d.pop("entity_ids")
        for entity_ids_item_data in _entity_ids:
            entity_ids_item = UUID(entity_ids_item_data)

            entity_ids.append(entity_ids_item)

        related_entity_selection = cls(
            entity_ids=entity_ids,
        )

        return related_entity_selection
