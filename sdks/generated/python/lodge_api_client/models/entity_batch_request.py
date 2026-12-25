from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.entity_batch_request_view import EntityBatchRequestView
from ..types import UNSET, Unset

T = TypeVar("T", bound="EntityBatchRequest")


@_attrs_define
class EntityBatchRequest:
    """
    Attributes:
        entity_ids (list[UUID]):
        fields (list[str] | Unset):
        include_all (bool | Unset):  Default: False.
        view (EntityBatchRequestView | Unset):  Default: EntityBatchRequestView.FULL.
    """

    entity_ids: list[UUID]
    fields: list[str] | Unset = UNSET
    include_all: bool | Unset = False
    view: EntityBatchRequestView | Unset = EntityBatchRequestView.FULL
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_ids = []
        for entity_ids_item_data in self.entity_ids:
            entity_ids_item = str(entity_ids_item_data)
            entity_ids.append(entity_ids_item)

        fields: list[str] | Unset = UNSET
        if not isinstance(self.fields, Unset):
            fields = self.fields

        include_all = self.include_all

        view: str | Unset = UNSET
        if not isinstance(self.view, Unset):
            view = self.view.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_ids": entity_ids,
            }
        )
        if fields is not UNSET:
            field_dict["fields"] = fields
        if include_all is not UNSET:
            field_dict["include_all"] = include_all
        if view is not UNSET:
            field_dict["view"] = view

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_ids = []
        _entity_ids = d.pop("entity_ids")
        for entity_ids_item_data in _entity_ids:
            entity_ids_item = UUID(entity_ids_item_data)

            entity_ids.append(entity_ids_item)

        fields = cast(list[str], d.pop("fields", UNSET))

        include_all = d.pop("include_all", UNSET)

        _view = d.pop("view", UNSET)
        view: EntityBatchRequestView | Unset
        if isinstance(_view, Unset):
            view = UNSET
        else:
            view = EntityBatchRequestView(_view)

        entity_batch_request = cls(
            entity_ids=entity_ids,
            fields=fields,
            include_all=include_all,
            view=view,
        )

        entity_batch_request.additional_properties = d
        return entity_batch_request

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
