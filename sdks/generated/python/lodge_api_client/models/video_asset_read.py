from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.video_asset_read_technical_metadata import VideoAssetReadTechnicalMetadata


T = TypeVar("T", bound="VideoAssetRead")


@_attrs_define
class VideoAssetRead:
    """
    Attributes:
        archived_at (datetime.datetime | None):
        content_type (str):
        created_at (datetime.datetime):
        duration_seconds (float | None):
        height (int | None):
        id (UUID):
        name (str):
        project_id (UUID):
        size_bytes (int):
        source_file_id (UUID):
        technical_metadata (VideoAssetReadTechnicalMetadata):
        updated_at (datetime.datetime):
        width (int | None):
    """

    archived_at: datetime.datetime | None
    content_type: str
    created_at: datetime.datetime
    duration_seconds: float | None
    height: int | None
    id: UUID
    name: str
    project_id: UUID
    size_bytes: int
    source_file_id: UUID
    technical_metadata: VideoAssetReadTechnicalMetadata
    updated_at: datetime.datetime
    width: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        archived_at: None | str
        if isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        content_type = self.content_type

        created_at = self.created_at.isoformat()

        duration_seconds: float | None
        duration_seconds = self.duration_seconds

        height: int | None
        height = self.height

        id = str(self.id)

        name = self.name

        project_id = str(self.project_id)

        size_bytes = self.size_bytes

        source_file_id = str(self.source_file_id)

        technical_metadata = self.technical_metadata.to_dict()

        updated_at = self.updated_at.isoformat()

        width: int | None
        width = self.width

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "archived_at": archived_at,
                "content_type": content_type,
                "created_at": created_at,
                "duration_seconds": duration_seconds,
                "height": height,
                "id": id,
                "name": name,
                "project_id": project_id,
                "size_bytes": size_bytes,
                "source_file_id": source_file_id,
                "technical_metadata": technical_metadata,
                "updated_at": updated_at,
                "width": width,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.video_asset_read_technical_metadata import VideoAssetReadTechnicalMetadata  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_archived_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        archived_at = _parse_archived_at(d.pop("archived_at"))

        content_type = d.pop("content_type")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_duration_seconds(data: object) -> float | None:
            if data is None:
                return data
            return cast(float | None, data)

        duration_seconds = _parse_duration_seconds(d.pop("duration_seconds"))

        def _parse_height(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        height = _parse_height(d.pop("height"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        size_bytes = d.pop("size_bytes")

        source_file_id = UUID(d.pop("source_file_id"))

        technical_metadata = VideoAssetReadTechnicalMetadata.from_dict(d.pop("technical_metadata"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_width(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        width = _parse_width(d.pop("width"))

        video_asset_read = cls(
            archived_at=archived_at,
            content_type=content_type,
            created_at=created_at,
            duration_seconds=duration_seconds,
            height=height,
            id=id,
            name=name,
            project_id=project_id,
            size_bytes=size_bytes,
            source_file_id=source_file_id,
            technical_metadata=technical_metadata,
            updated_at=updated_at,
            width=width,
        )

        video_asset_read.additional_properties = d
        return video_asset_read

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
