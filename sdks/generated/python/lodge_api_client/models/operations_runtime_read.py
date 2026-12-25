from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.runtime_object_read import RuntimeObjectRead
    from ..models.runtime_object_type_read import RuntimeObjectTypeRead


T = TypeVar("T", bound="OperationsRuntimeRead")


@_attrs_define
class OperationsRuntimeRead:
    """
    Attributes:
        object_types (list[RuntimeObjectTypeRead]):
        objects (list[RuntimeObjectRead]):
        has_more (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 200.
        next_offset (int | None | Unset):
        offset (int | Unset):  Default: 0.
        total (int | None | Unset):
        truncated (bool | Unset):  Default: False.
    """

    object_types: list[RuntimeObjectTypeRead]
    objects: list[RuntimeObjectRead]
    has_more: bool | Unset = False
    limit: int | Unset = 200
    next_offset: int | None | Unset = UNSET
    offset: int | Unset = 0
    total: int | None | Unset = UNSET
    truncated: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        object_types = []
        for object_types_item_data in self.object_types:
            object_types_item = object_types_item_data.to_dict()
            object_types.append(object_types_item)

        objects = []
        for objects_item_data in self.objects:
            objects_item = objects_item_data.to_dict()
            objects.append(objects_item)

        has_more = self.has_more

        limit = self.limit

        next_offset: int | None | Unset
        if isinstance(self.next_offset, Unset):
            next_offset = UNSET
        else:
            next_offset = self.next_offset

        offset = self.offset

        total: int | None | Unset
        if isinstance(self.total, Unset):
            total = UNSET
        else:
            total = self.total

        truncated = self.truncated

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "object_types": object_types,
                "objects": objects,
            }
        )
        if has_more is not UNSET:
            field_dict["has_more"] = has_more
        if limit is not UNSET:
            field_dict["limit"] = limit
        if next_offset is not UNSET:
            field_dict["next_offset"] = next_offset
        if offset is not UNSET:
            field_dict["offset"] = offset
        if total is not UNSET:
            field_dict["total"] = total
        if truncated is not UNSET:
            field_dict["truncated"] = truncated

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.runtime_object_read import RuntimeObjectRead  # noqa: PLC0415
        from ..models.runtime_object_type_read import RuntimeObjectTypeRead  # noqa: PLC0415

        d = dict(src_dict)
        object_types = []
        _object_types = d.pop("object_types")
        for object_types_item_data in _object_types:
            object_types_item = RuntimeObjectTypeRead.from_dict(object_types_item_data)

            object_types.append(object_types_item)

        objects = []
        _objects = d.pop("objects")
        for objects_item_data in _objects:
            objects_item = RuntimeObjectRead.from_dict(objects_item_data)

            objects.append(objects_item)

        has_more = d.pop("has_more", UNSET)

        limit = d.pop("limit", UNSET)

        def _parse_next_offset(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        next_offset = _parse_next_offset(d.pop("next_offset", UNSET))

        offset = d.pop("offset", UNSET)

        def _parse_total(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        total = _parse_total(d.pop("total", UNSET))

        truncated = d.pop("truncated", UNSET)

        operations_runtime_read = cls(
            object_types=object_types,
            objects=objects,
            has_more=has_more,
            limit=limit,
            next_offset=next_offset,
            offset=offset,
            total=total,
            truncated=truncated,
        )

        operations_runtime_read.additional_properties = d
        return operations_runtime_read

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
