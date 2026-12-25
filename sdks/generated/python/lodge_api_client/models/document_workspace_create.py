from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.document_workspace_create_content_format import DocumentWorkspaceCreateContentFormat
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.document_workspace_create_legacy_blocknote_json_type_0 import (
        DocumentWorkspaceCreateLegacyBlocknoteJsonType0,
    )
    from ..models.document_workspace_create_settings_json_type_0 import DocumentWorkspaceCreateSettingsJsonType0


T = TypeVar("T", bound="DocumentWorkspaceCreate")


@_attrs_define
class DocumentWorkspaceCreate:
    """
    Attributes:
        content_format (DocumentWorkspaceCreateContentFormat | Unset):  Default:
            DocumentWorkspaceCreateContentFormat.BLOCKNOTE_JSON.
        description (None | str | Unset):
        legacy_blocknote_json (DocumentWorkspaceCreateLegacyBlocknoteJsonType0 | None | Unset):
        materialized_text (None | str | Unset):
        name (None | str | Unset):
        settings_json (DocumentWorkspaceCreateSettingsJsonType0 | None | Unset):
        source_document_id (None | Unset | UUID):
    """

    content_format: DocumentWorkspaceCreateContentFormat | Unset = DocumentWorkspaceCreateContentFormat.BLOCKNOTE_JSON
    description: None | str | Unset = UNSET
    legacy_blocknote_json: DocumentWorkspaceCreateLegacyBlocknoteJsonType0 | None | Unset = UNSET
    materialized_text: None | str | Unset = UNSET
    name: None | str | Unset = UNSET
    settings_json: DocumentWorkspaceCreateSettingsJsonType0 | None | Unset = UNSET
    source_document_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.document_workspace_create_legacy_blocknote_json_type_0 import (
            DocumentWorkspaceCreateLegacyBlocknoteJsonType0,  # noqa: PLC0415
        )
        from ..models.document_workspace_create_settings_json_type_0 import DocumentWorkspaceCreateSettingsJsonType0  # noqa: PLC0415

        content_format: str | Unset = UNSET
        if not isinstance(self.content_format, Unset):
            content_format = self.content_format.value

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        legacy_blocknote_json: dict[str, Any] | None | Unset
        if isinstance(self.legacy_blocknote_json, Unset):
            legacy_blocknote_json = UNSET
        elif isinstance(self.legacy_blocknote_json, DocumentWorkspaceCreateLegacyBlocknoteJsonType0):
            legacy_blocknote_json = self.legacy_blocknote_json.to_dict()
        else:
            legacy_blocknote_json = self.legacy_blocknote_json

        materialized_text: None | str | Unset
        if isinstance(self.materialized_text, Unset):
            materialized_text = UNSET
        else:
            materialized_text = self.materialized_text

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        settings_json: dict[str, Any] | None | Unset
        if isinstance(self.settings_json, Unset):
            settings_json = UNSET
        elif isinstance(self.settings_json, DocumentWorkspaceCreateSettingsJsonType0):
            settings_json = self.settings_json.to_dict()
        else:
            settings_json = self.settings_json

        source_document_id: None | str | Unset
        if isinstance(self.source_document_id, Unset):
            source_document_id = UNSET
        elif isinstance(self.source_document_id, UUID):
            source_document_id = str(self.source_document_id)
        else:
            source_document_id = self.source_document_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if content_format is not UNSET:
            field_dict["content_format"] = content_format
        if description is not UNSET:
            field_dict["description"] = description
        if legacy_blocknote_json is not UNSET:
            field_dict["legacy_blocknote_json"] = legacy_blocknote_json
        if materialized_text is not UNSET:
            field_dict["materialized_text"] = materialized_text
        if name is not UNSET:
            field_dict["name"] = name
        if settings_json is not UNSET:
            field_dict["settings_json"] = settings_json
        if source_document_id is not UNSET:
            field_dict["source_document_id"] = source_document_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_workspace_create_legacy_blocknote_json_type_0 import (
            DocumentWorkspaceCreateLegacyBlocknoteJsonType0,  # noqa: PLC0415
        )
        from ..models.document_workspace_create_settings_json_type_0 import DocumentWorkspaceCreateSettingsJsonType0  # noqa: PLC0415

        d = dict(src_dict)
        _content_format = d.pop("content_format", UNSET)
        content_format: DocumentWorkspaceCreateContentFormat | Unset
        if isinstance(_content_format, Unset):
            content_format = UNSET
        else:
            content_format = DocumentWorkspaceCreateContentFormat(_content_format)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_legacy_blocknote_json(
            data: object,
        ) -> DocumentWorkspaceCreateLegacyBlocknoteJsonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                legacy_blocknote_json_type_0 = DocumentWorkspaceCreateLegacyBlocknoteJsonType0.from_dict(data)

                return legacy_blocknote_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DocumentWorkspaceCreateLegacyBlocknoteJsonType0 | None | Unset, data)

        legacy_blocknote_json = _parse_legacy_blocknote_json(d.pop("legacy_blocknote_json", UNSET))

        def _parse_materialized_text(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        materialized_text = _parse_materialized_text(d.pop("materialized_text", UNSET))

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        def _parse_settings_json(data: object) -> DocumentWorkspaceCreateSettingsJsonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                settings_json_type_0 = DocumentWorkspaceCreateSettingsJsonType0.from_dict(data)

                return settings_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DocumentWorkspaceCreateSettingsJsonType0 | None | Unset, data)

        settings_json = _parse_settings_json(d.pop("settings_json", UNSET))

        def _parse_source_document_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_document_id_type_0 = UUID(data)

                return source_document_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        source_document_id = _parse_source_document_id(d.pop("source_document_id", UNSET))

        document_workspace_create = cls(
            content_format=content_format,
            description=description,
            legacy_blocknote_json=legacy_blocknote_json,
            materialized_text=materialized_text,
            name=name,
            settings_json=settings_json,
            source_document_id=source_document_id,
        )

        document_workspace_create.additional_properties = d
        return document_workspace_create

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
