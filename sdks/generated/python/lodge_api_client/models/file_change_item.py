from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.file_change_item_conflict_type_0 import FileChangeItemConflictType0
from ..models.file_change_item_status import FileChangeItemStatus

T = TypeVar("T", bound="FileChangeItem")


@_attrs_define
class FileChangeItem:
    """
    Attributes:
        base (None | str): The file as Lodge last wrote it.
        conflict (FileChangeItemConflictType0 | None):
        ours (None | str): The file now.
        path (str):
        result (None | str): What the update writes; null deletes. A conflict's text carries markers.
        status (FileChangeItemStatus):
        theirs (None | str): The file in the new version.
    """

    base: None | str
    conflict: FileChangeItemConflictType0 | None
    ours: None | str
    path: str
    result: None | str
    status: FileChangeItemStatus
    theirs: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        base: None | str
        base = self.base

        conflict: None | str
        if isinstance(self.conflict, FileChangeItemConflictType0):
            conflict = self.conflict.value
        else:
            conflict = self.conflict

        ours: None | str
        ours = self.ours

        path = self.path

        result: None | str
        result = self.result

        status = self.status.value

        theirs: None | str
        theirs = self.theirs

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "base": base,
                "conflict": conflict,
                "ours": ours,
                "path": path,
                "result": result,
                "status": status,
                "theirs": theirs,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_base(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        base = _parse_base(d.pop("base"))

        def _parse_conflict(data: object) -> FileChangeItemConflictType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                conflict_type_0 = FileChangeItemConflictType0(data)

                return conflict_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(FileChangeItemConflictType0 | None, data)

        conflict = _parse_conflict(d.pop("conflict"))

        def _parse_ours(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        ours = _parse_ours(d.pop("ours"))

        path = d.pop("path")

        def _parse_result(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        result = _parse_result(d.pop("result"))

        status = FileChangeItemStatus(d.pop("status"))

        def _parse_theirs(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        theirs = _parse_theirs(d.pop("theirs"))

        file_change_item = cls(
            base=base,
            conflict=conflict,
            ours=ours,
            path=path,
            result=result,
            status=status,
            theirs=theirs,
        )

        file_change_item.additional_properties = d
        return file_change_item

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
