from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_row import EntityRow


T = TypeVar("T", bound="EntityPage")


@_attrs_define
class EntityPage:
    """
    Attributes:
        effective_limit (int):
        has_more (bool):
        items (list[EntityRow]):
        limit (int):
        next_cursor (None | str):
        requested_limit (int):
        total (int | None): null unless include_total was requested.
    """

    effective_limit: int
    has_more: bool
    items: list[EntityRow]
    limit: int
    next_cursor: None | str
    requested_limit: int
    total: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        effective_limit = self.effective_limit

        has_more = self.has_more

        items = []
        for items_item_data in self.items:
            items_item = items_item_data.to_dict()
            items.append(items_item)

        limit = self.limit

        next_cursor: None | str
        next_cursor = self.next_cursor

        requested_limit = self.requested_limit

        total: int | None
        total = self.total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "effective_limit": effective_limit,
                "has_more": has_more,
                "items": items,
                "limit": limit,
                "next_cursor": next_cursor,
                "requested_limit": requested_limit,
                "total": total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_row import EntityRow  # noqa: PLC0415

        d = dict(src_dict)
        effective_limit = d.pop("effective_limit")

        has_more = d.pop("has_more")

        items = []
        _items = d.pop("items")
        for items_item_data in _items:
            items_item = EntityRow.from_dict(items_item_data)

            items.append(items_item)

        limit = d.pop("limit")

        def _parse_next_cursor(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        next_cursor = _parse_next_cursor(d.pop("next_cursor"))

        requested_limit = d.pop("requested_limit")

        def _parse_total(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        total = _parse_total(d.pop("total"))

        entity_page = cls(
            effective_limit=effective_limit,
            has_more=has_more,
            items=items,
            limit=limit,
            next_cursor=next_cursor,
            requested_limit=requested_limit,
            total=total,
        )

        entity_page.additional_properties = d
        return entity_page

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
