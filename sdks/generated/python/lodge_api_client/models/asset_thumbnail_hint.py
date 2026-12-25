from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="AssetThumbnailHint")


@_attrs_define
class AssetThumbnailHint:
    """Cheap, batch-loaded extras the frontend uses to render a real,
    content-aware thumbnail (not a generic kind icon).

    All fields are optional — kinds that have no meaningful enrichment
    omit them. Loaded by a single batched query per workspace kind in
    :func:`backend.modules.assets.workspace_service.list_project_assets`,
    so populating these does NOT add a per-row roundtrip.

        Attributes:
            columns (list[str] | Unset):
            content_format (None | str | Unset):
            mime_type (None | str | Unset):
            preview_text (None | str | Unset):
            processing_status (None | str | Unset):
            source_code (None | str | Unset):
            source_type (None | str | Unset):
    """

    columns: list[str] | Unset = UNSET
    content_format: None | str | Unset = UNSET
    mime_type: None | str | Unset = UNSET
    preview_text: None | str | Unset = UNSET
    processing_status: None | str | Unset = UNSET
    source_code: None | str | Unset = UNSET
    source_type: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        columns: list[str] | Unset = UNSET
        if not isinstance(self.columns, Unset):
            columns = self.columns

        content_format: None | str | Unset
        if isinstance(self.content_format, Unset):
            content_format = UNSET
        else:
            content_format = self.content_format

        mime_type: None | str | Unset
        if isinstance(self.mime_type, Unset):
            mime_type = UNSET
        else:
            mime_type = self.mime_type

        preview_text: None | str | Unset
        if isinstance(self.preview_text, Unset):
            preview_text = UNSET
        else:
            preview_text = self.preview_text

        processing_status: None | str | Unset
        if isinstance(self.processing_status, Unset):
            processing_status = UNSET
        else:
            processing_status = self.processing_status

        source_code: None | str | Unset
        if isinstance(self.source_code, Unset):
            source_code = UNSET
        else:
            source_code = self.source_code

        source_type: None | str | Unset
        if isinstance(self.source_type, Unset):
            source_type = UNSET
        else:
            source_type = self.source_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if columns is not UNSET:
            field_dict["columns"] = columns
        if content_format is not UNSET:
            field_dict["content_format"] = content_format
        if mime_type is not UNSET:
            field_dict["mime_type"] = mime_type
        if preview_text is not UNSET:
            field_dict["preview_text"] = preview_text
        if processing_status is not UNSET:
            field_dict["processing_status"] = processing_status
        if source_code is not UNSET:
            field_dict["source_code"] = source_code
        if source_type is not UNSET:
            field_dict["source_type"] = source_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        columns = cast(list[str], d.pop("columns", UNSET))

        def _parse_content_format(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        content_format = _parse_content_format(d.pop("content_format", UNSET))

        def _parse_mime_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        mime_type = _parse_mime_type(d.pop("mime_type", UNSET))

        def _parse_preview_text(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        preview_text = _parse_preview_text(d.pop("preview_text", UNSET))

        def _parse_processing_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        processing_status = _parse_processing_status(d.pop("processing_status", UNSET))

        def _parse_source_code(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_code = _parse_source_code(d.pop("source_code", UNSET))

        def _parse_source_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        source_type = _parse_source_type(d.pop("source_type", UNSET))

        asset_thumbnail_hint = cls(
            columns=columns,
            content_format=content_format,
            mime_type=mime_type,
            preview_text=preview_text,
            processing_status=processing_status,
            source_code=source_code,
            source_type=source_type,
        )

        asset_thumbnail_hint.additional_properties = d
        return asset_thumbnail_hint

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
