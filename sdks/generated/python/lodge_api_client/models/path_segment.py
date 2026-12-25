from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.path_segment_kind import PathSegmentKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="PathSegment")


@_attrs_define
class PathSegment:
    """
    Attributes:
        id (UUID):
        name (str):
        kind (PathSegmentKind | Unset):  Default: PathSegmentKind.FOLDER.
    """

    id: UUID
    name: str
    kind: PathSegmentKind | Unset = PathSegmentKind.FOLDER
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        name = self.name

        kind: str | Unset = UNSET
        if not isinstance(self.kind, Unset):
            kind = self.kind.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "name": name,
            }
        )
        if kind is not UNSET:
            field_dict["kind"] = kind

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        name = d.pop("name")

        _kind = d.pop("kind", UNSET)
        kind: PathSegmentKind | Unset
        if isinstance(_kind, Unset):
            kind = UNSET
        else:
            kind = PathSegmentKind(_kind)

        path_segment = cls(
            id=id,
            name=name,
            kind=kind,
        )

        path_segment.additional_properties = d
        return path_segment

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
