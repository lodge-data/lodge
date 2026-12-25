from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_batch_ref import EntityBatchRef
    from ..models.entity_relationships_batch_item import EntityRelationshipsBatchItem


T = TypeVar("T", bound="EntityRelationshipsBatch")


@_attrs_define
class EntityRelationshipsBatch:
    """
    Attributes:
        items (list[EntityRelationshipsBatchItem]):
        valid_at (datetime.datetime | None):
        valid_from (datetime.datetime | None):
        valid_to (datetime.datetime | None):
        refs (list[EntityBatchRef] | None | Unset): One entry per requested id, in request order, when the request
            listed `entity_ids`: merged ids redirect to their survivor, deleted ids carry their tombstone and unreadable ids
            are `not_found`.
    """

    items: list[EntityRelationshipsBatchItem]
    valid_at: datetime.datetime | None
    valid_from: datetime.datetime | None
    valid_to: datetime.datetime | None
    refs: list[EntityBatchRef] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        items = []
        for items_item_data in self.items:
            items_item = items_item_data.to_dict()
            items.append(items_item)

        valid_at: None | str
        if isinstance(self.valid_at, datetime.datetime):
            valid_at = self.valid_at.isoformat()
        else:
            valid_at = self.valid_at

        valid_from: None | str
        if isinstance(self.valid_from, datetime.datetime):
            valid_from = self.valid_from.isoformat()
        else:
            valid_from = self.valid_from

        valid_to: None | str
        if isinstance(self.valid_to, datetime.datetime):
            valid_to = self.valid_to.isoformat()
        else:
            valid_to = self.valid_to

        refs: list[dict[str, Any]] | None | Unset
        if isinstance(self.refs, Unset):
            refs = UNSET
        elif isinstance(self.refs, list):
            refs = []
            for refs_type_0_item_data in self.refs:
                refs_type_0_item = refs_type_0_item_data.to_dict()
                refs.append(refs_type_0_item)

        else:
            refs = self.refs

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "items": items,
                "valid_at": valid_at,
                "valid_from": valid_from,
                "valid_to": valid_to,
            }
        )
        if refs is not UNSET:
            field_dict["refs"] = refs

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_batch_ref import EntityBatchRef  # noqa: PLC0415
        from ..models.entity_relationships_batch_item import EntityRelationshipsBatchItem  # noqa: PLC0415

        d = dict(src_dict)
        items = []
        _items = d.pop("items")
        for items_item_data in _items:
            items_item = EntityRelationshipsBatchItem.from_dict(items_item_data)

            items.append(items_item)

        def _parse_valid_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_at_type_0 = datetime.datetime.fromisoformat(data)

                return valid_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        valid_at = _parse_valid_at(d.pop("valid_at"))

        def _parse_valid_from(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_from_type_0 = datetime.datetime.fromisoformat(data)

                return valid_from_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        valid_from = _parse_valid_from(d.pop("valid_from"))

        def _parse_valid_to(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                valid_to_type_0 = datetime.datetime.fromisoformat(data)

                return valid_to_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        valid_to = _parse_valid_to(d.pop("valid_to"))

        def _parse_refs(data: object) -> list[EntityBatchRef] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                refs_type_0 = []
                _refs_type_0 = data
                for refs_type_0_item_data in _refs_type_0:
                    refs_type_0_item = EntityBatchRef.from_dict(refs_type_0_item_data)

                    refs_type_0.append(refs_type_0_item)

                return refs_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[EntityBatchRef] | None | Unset, data)

        refs = _parse_refs(d.pop("refs", UNSET))

        entity_relationships_batch = cls(
            items=items,
            valid_at=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
            refs=refs,
        )

        entity_relationships_batch.additional_properties = d
        return entity_relationships_batch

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
