from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="UploadSessionCreate")


@_attrs_define
class UploadSessionCreate:
    """What a client declares before sending the first chunk.

    The string bounds match the session table's columns. A table model
    does not validate its own field lengths, so without them an
    over-long name reaches PostgreSQL and comes back as a 500 rather
    than a refusal the caller can read. The stored name is sanitized
    again at the sink, where the file asset is created.

        Attributes:
            filename (str):
            size_bytes (int):
            content_type (str | Unset):  Default: 'application/octet-stream'.
    """

    filename: str
    size_bytes: int
    content_type: str | Unset = "application/octet-stream"
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        filename = self.filename

        size_bytes = self.size_bytes

        content_type = self.content_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "filename": filename,
                "size_bytes": size_bytes,
            }
        )
        if content_type is not UNSET:
            field_dict["content_type"] = content_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        filename = d.pop("filename")

        size_bytes = d.pop("size_bytes")

        content_type = d.pop("content_type", UNSET)

        upload_session_create = cls(
            filename=filename,
            size_bytes=size_bytes,
            content_type=content_type,
        )

        upload_session_create.additional_properties = d
        return upload_session_create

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
