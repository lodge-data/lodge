from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.item_ref_in import ItemRefIn


T = TypeVar("T", bound="MoveRequest")


@_attrs_define
class MoveRequest:
    """
    Attributes:
        destination_id (UUID):
        items (list[ItemRefIn]):
        confirmation_token (None | str | Unset):
        keep_sharing (bool | Unset):  Default: False.
    """

    destination_id: UUID
    items: list[ItemRefIn]
    confirmation_token: None | str | Unset = UNSET
    keep_sharing: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        destination_id = str(self.destination_id)

        items = []
        for items_item_data in self.items:
            items_item = items_item_data.to_dict()
            items.append(items_item)

        confirmation_token: None | str | Unset
        if isinstance(self.confirmation_token, Unset):
            confirmation_token = UNSET
        else:
            confirmation_token = self.confirmation_token

        keep_sharing = self.keep_sharing

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "destination_id": destination_id,
                "items": items,
            }
        )
        if confirmation_token is not UNSET:
            field_dict["confirmation_token"] = confirmation_token
        if keep_sharing is not UNSET:
            field_dict["keep_sharing"] = keep_sharing

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.item_ref_in import ItemRefIn  # noqa: PLC0415

        d = dict(src_dict)
        destination_id = UUID(d.pop("destination_id"))

        items = []
        _items = d.pop("items")
        for items_item_data in _items:
            items_item = ItemRefIn.from_dict(items_item_data)

            items.append(items_item)

        def _parse_confirmation_token(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        confirmation_token = _parse_confirmation_token(d.pop("confirmation_token", UNSET))

        keep_sharing = d.pop("keep_sharing", UNSET)

        move_request = cls(
            destination_id=destination_id,
            items=items,
            confirmation_token=confirmation_token,
            keep_sharing=keep_sharing,
        )

        move_request.additional_properties = d
        return move_request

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
