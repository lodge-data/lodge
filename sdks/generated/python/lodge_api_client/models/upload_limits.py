from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="UploadLimits")


@_attrs_define
class UploadLimits:
    """The sizes and lifetime a client plans an upload with.

    Attributes:
        chunk_bytes (int):
        direct_upload_bytes (int):
        max_file_bytes (int):
        session_ttl_seconds (int):
    """

    chunk_bytes: int
    direct_upload_bytes: int
    max_file_bytes: int
    session_ttl_seconds: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        chunk_bytes = self.chunk_bytes

        direct_upload_bytes = self.direct_upload_bytes

        max_file_bytes = self.max_file_bytes

        session_ttl_seconds = self.session_ttl_seconds

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "chunk_bytes": chunk_bytes,
                "direct_upload_bytes": direct_upload_bytes,
                "max_file_bytes": max_file_bytes,
                "session_ttl_seconds": session_ttl_seconds,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        chunk_bytes = d.pop("chunk_bytes")

        direct_upload_bytes = d.pop("direct_upload_bytes")

        max_file_bytes = d.pop("max_file_bytes")

        session_ttl_seconds = d.pop("session_ttl_seconds")

        upload_limits = cls(
            chunk_bytes=chunk_bytes,
            direct_upload_bytes=direct_upload_bytes,
            max_file_bytes=max_file_bytes,
            session_ttl_seconds=session_ttl_seconds,
        )

        upload_limits.additional_properties = d
        return upload_limits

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
