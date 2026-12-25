from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="RunFileDeliverable")


@_attrs_define
class RunFileDeliverable:
    """One reviewer-facing file document a pipeline run delivered.

    Attributes:
        content_type (str):
        file_id (str):
        filename (str):
        size_bytes (int):
    """

    content_type: str
    file_id: str
    filename: str
    size_bytes: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        content_type = self.content_type

        file_id = self.file_id

        filename = self.filename

        size_bytes = self.size_bytes

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "content_type": content_type,
                "file_id": file_id,
                "filename": filename,
                "size_bytes": size_bytes,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        content_type = d.pop("content_type")

        file_id = d.pop("file_id")

        filename = d.pop("filename")

        size_bytes = d.pop("size_bytes")

        run_file_deliverable = cls(
            content_type=content_type,
            file_id=file_id,
            filename=filename,
            size_bytes=size_bytes,
        )

        run_file_deliverable.additional_properties = d
        return run_file_deliverable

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
