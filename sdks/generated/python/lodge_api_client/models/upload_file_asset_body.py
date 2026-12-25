from __future__ import annotations

import datetime
from collections.abc import Mapping
from io import BytesIO
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from .. import types
from ..models.upload_file_asset_body_media_role_type_0 import UploadFileAssetBodyMediaRoleType0
from ..models.upload_file_asset_body_media_source_class_type_0 import UploadFileAssetBodyMediaSourceClassType0
from ..types import UNSET, File, Unset

T = TypeVar("T", bound="UploadFileAssetBody")


@_attrs_define
class UploadFileAssetBody:
    """
    Attributes:
        file (File):
        media_caption (None | str | Unset):
        media_captured_at (datetime.datetime | None | Unset):
        media_collection_id (None | str | Unset):
        media_footprint (None | str | Unset):
        media_latitude (float | None | Unset):
        media_longitude (float | None | Unset):
        media_role (None | Unset | UploadFileAssetBodyMediaRoleType0):
        media_source_class (None | Unset | UploadFileAssetBodyMediaSourceClassType0):
        media_source_label (None | str | Unset):
    """

    file: File
    media_caption: None | str | Unset = UNSET
    media_captured_at: datetime.datetime | None | Unset = UNSET
    media_collection_id: None | str | Unset = UNSET
    media_footprint: None | str | Unset = UNSET
    media_latitude: float | None | Unset = UNSET
    media_longitude: float | None | Unset = UNSET
    media_role: None | Unset | UploadFileAssetBodyMediaRoleType0 = UNSET
    media_source_class: None | Unset | UploadFileAssetBodyMediaSourceClassType0 = UNSET
    media_source_label: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        file = self.file.to_tuple()

        media_caption: None | str | Unset
        if isinstance(self.media_caption, Unset):
            media_caption = UNSET
        else:
            media_caption = self.media_caption

        media_captured_at: None | str | Unset
        if isinstance(self.media_captured_at, Unset):
            media_captured_at = UNSET
        elif isinstance(self.media_captured_at, datetime.datetime):
            media_captured_at = self.media_captured_at.isoformat()
        else:
            media_captured_at = self.media_captured_at

        media_collection_id: None | str | Unset
        if isinstance(self.media_collection_id, Unset):
            media_collection_id = UNSET
        else:
            media_collection_id = self.media_collection_id

        media_footprint: None | str | Unset
        if isinstance(self.media_footprint, Unset):
            media_footprint = UNSET
        else:
            media_footprint = self.media_footprint

        media_latitude: float | None | Unset
        if isinstance(self.media_latitude, Unset):
            media_latitude = UNSET
        else:
            media_latitude = self.media_latitude

        media_longitude: float | None | Unset
        if isinstance(self.media_longitude, Unset):
            media_longitude = UNSET
        else:
            media_longitude = self.media_longitude

        media_role: None | str | Unset
        if isinstance(self.media_role, Unset):
            media_role = UNSET
        elif isinstance(self.media_role, UploadFileAssetBodyMediaRoleType0):
            media_role = self.media_role.value
        else:
            media_role = self.media_role

        media_source_class: None | str | Unset
        if isinstance(self.media_source_class, Unset):
            media_source_class = UNSET
        elif isinstance(self.media_source_class, UploadFileAssetBodyMediaSourceClassType0):
            media_source_class = self.media_source_class.value
        else:
            media_source_class = self.media_source_class

        media_source_label: None | str | Unset
        if isinstance(self.media_source_label, Unset):
            media_source_label = UNSET
        else:
            media_source_label = self.media_source_label

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "file": file,
            }
        )
        if media_caption is not UNSET:
            field_dict["media_caption"] = media_caption
        if media_captured_at is not UNSET:
            field_dict["media_captured_at"] = media_captured_at
        if media_collection_id is not UNSET:
            field_dict["media_collection_id"] = media_collection_id
        if media_footprint is not UNSET:
            field_dict["media_footprint"] = media_footprint
        if media_latitude is not UNSET:
            field_dict["media_latitude"] = media_latitude
        if media_longitude is not UNSET:
            field_dict["media_longitude"] = media_longitude
        if media_role is not UNSET:
            field_dict["media_role"] = media_role
        if media_source_class is not UNSET:
            field_dict["media_source_class"] = media_source_class
        if media_source_label is not UNSET:
            field_dict["media_source_label"] = media_source_label

        return field_dict

    def to_multipart(self) -> types.RequestFiles:
        files: types.RequestFiles = []

        files.append(("file", self.file.to_tuple()))

        if not isinstance(self.media_caption, Unset):
            if isinstance(self.media_caption, str):
                files.append(("media_caption", (None, str(self.media_caption).encode(), "text/plain")))
            else:
                files.append(("media_caption", (None, str(self.media_caption).encode(), "text/plain")))

        if not isinstance(self.media_captured_at, Unset):
            if isinstance(self.media_captured_at, datetime.datetime):
                files.append(("media_captured_at", (None, self.media_captured_at.isoformat().encode(), "text/plain")))
            else:
                files.append(("media_captured_at", (None, str(self.media_captured_at).encode(), "text/plain")))

        if not isinstance(self.media_collection_id, Unset):
            if isinstance(self.media_collection_id, str):
                files.append(("media_collection_id", (None, str(self.media_collection_id).encode(), "text/plain")))
            else:
                files.append(("media_collection_id", (None, str(self.media_collection_id).encode(), "text/plain")))

        if not isinstance(self.media_footprint, Unset):
            if isinstance(self.media_footprint, str):
                files.append(("media_footprint", (None, str(self.media_footprint).encode(), "text/plain")))
            else:
                files.append(("media_footprint", (None, str(self.media_footprint).encode(), "text/plain")))

        if not isinstance(self.media_latitude, Unset):
            if isinstance(self.media_latitude, float):
                files.append(("media_latitude", (None, str(self.media_latitude).encode(), "text/plain")))
            else:
                files.append(("media_latitude", (None, str(self.media_latitude).encode(), "text/plain")))

        if not isinstance(self.media_longitude, Unset):
            if isinstance(self.media_longitude, float):
                files.append(("media_longitude", (None, str(self.media_longitude).encode(), "text/plain")))
            else:
                files.append(("media_longitude", (None, str(self.media_longitude).encode(), "text/plain")))

        if not isinstance(self.media_role, Unset):
            if isinstance(self.media_role, UploadFileAssetBodyMediaRoleType0):
                files.append(("media_role", (None, str(self.media_role.value).encode(), "text/plain")))
            else:
                files.append(("media_role", (None, str(self.media_role).encode(), "text/plain")))

        if not isinstance(self.media_source_class, Unset):
            if isinstance(self.media_source_class, UploadFileAssetBodyMediaSourceClassType0):
                files.append(("media_source_class", (None, str(self.media_source_class.value).encode(), "text/plain")))
            else:
                files.append(("media_source_class", (None, str(self.media_source_class).encode(), "text/plain")))

        if not isinstance(self.media_source_label, Unset):
            if isinstance(self.media_source_label, str):
                files.append(("media_source_label", (None, str(self.media_source_label).encode(), "text/plain")))
            else:
                files.append(("media_source_label", (None, str(self.media_source_label).encode(), "text/plain")))

        for prop_name, prop in self.additional_properties.items():
            files.append((prop_name, (None, str(prop).encode(), "text/plain")))

        return files

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        file = File(payload=BytesIO(d.pop("file")))

        def _parse_media_caption(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        media_caption = _parse_media_caption(d.pop("media_caption", UNSET))

        def _parse_media_captured_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                media_captured_at_type_0 = datetime.datetime.fromisoformat(data)

                return media_captured_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        media_captured_at = _parse_media_captured_at(d.pop("media_captured_at", UNSET))

        def _parse_media_collection_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        media_collection_id = _parse_media_collection_id(d.pop("media_collection_id", UNSET))

        def _parse_media_footprint(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        media_footprint = _parse_media_footprint(d.pop("media_footprint", UNSET))

        def _parse_media_latitude(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        media_latitude = _parse_media_latitude(d.pop("media_latitude", UNSET))

        def _parse_media_longitude(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        media_longitude = _parse_media_longitude(d.pop("media_longitude", UNSET))

        def _parse_media_role(data: object) -> None | Unset | UploadFileAssetBodyMediaRoleType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                media_role_type_0 = UploadFileAssetBodyMediaRoleType0(data)

                return media_role_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UploadFileAssetBodyMediaRoleType0, data)

        media_role = _parse_media_role(d.pop("media_role", UNSET))

        def _parse_media_source_class(data: object) -> None | Unset | UploadFileAssetBodyMediaSourceClassType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                media_source_class_type_0 = UploadFileAssetBodyMediaSourceClassType0(data)

                return media_source_class_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UploadFileAssetBodyMediaSourceClassType0, data)

        media_source_class = _parse_media_source_class(d.pop("media_source_class", UNSET))

        def _parse_media_source_label(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        media_source_label = _parse_media_source_label(d.pop("media_source_label", UNSET))

        upload_file_asset_body = cls(
            file=file,
            media_caption=media_caption,
            media_captured_at=media_captured_at,
            media_collection_id=media_collection_id,
            media_footprint=media_footprint,
            media_latitude=media_latitude,
            media_longitude=media_longitude,
            media_role=media_role,
            media_source_class=media_source_class,
            media_source_label=media_source_label,
        )

        upload_file_asset_body.additional_properties = d
        return upload_file_asset_body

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
