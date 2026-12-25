from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.document_element_read_metadata_json import DocumentElementReadMetadataJson


T = TypeVar("T", bound="DocumentElementRead")


@_attrs_define
class DocumentElementRead:
    """
    Attributes:
        document_id (UUID):
        element_id (str):
        element_index (int):
        element_type (str):
        id (UUID):
        metadata_json (DocumentElementReadMetadataJson):
        page_number (int | None):
        parent_element_id (None | str):
        section_path (list[str]):
        text (str):
        text_as_html (None | str):
    """

    document_id: UUID
    element_id: str
    element_index: int
    element_type: str
    id: UUID
    metadata_json: DocumentElementReadMetadataJson
    page_number: int | None
    parent_element_id: None | str
    section_path: list[str]
    text: str
    text_as_html: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        document_id = str(self.document_id)

        element_id = self.element_id

        element_index = self.element_index

        element_type = self.element_type

        id = str(self.id)

        metadata_json = self.metadata_json.to_dict()

        page_number: int | None
        page_number = self.page_number

        parent_element_id: None | str
        parent_element_id = self.parent_element_id

        section_path = self.section_path

        text = self.text

        text_as_html: None | str
        text_as_html = self.text_as_html

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "document_id": document_id,
                "element_id": element_id,
                "element_index": element_index,
                "element_type": element_type,
                "id": id,
                "metadata_json": metadata_json,
                "page_number": page_number,
                "parent_element_id": parent_element_id,
                "section_path": section_path,
                "text": text,
                "text_as_html": text_as_html,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_element_read_metadata_json import DocumentElementReadMetadataJson  # noqa: PLC0415

        d = dict(src_dict)
        document_id = UUID(d.pop("document_id"))

        element_id = d.pop("element_id")

        element_index = d.pop("element_index")

        element_type = d.pop("element_type")

        id = UUID(d.pop("id"))

        metadata_json = DocumentElementReadMetadataJson.from_dict(d.pop("metadata_json"))

        def _parse_page_number(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        page_number = _parse_page_number(d.pop("page_number"))

        def _parse_parent_element_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        parent_element_id = _parse_parent_element_id(d.pop("parent_element_id"))

        section_path = cast(list[str], d.pop("section_path"))

        text = d.pop("text")

        def _parse_text_as_html(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        text_as_html = _parse_text_as_html(d.pop("text_as_html"))

        document_element_read = cls(
            document_id=document_id,
            element_id=element_id,
            element_index=element_index,
            element_type=element_type,
            id=id,
            metadata_json=metadata_json,
            page_number=page_number,
            parent_element_id=parent_element_id,
            section_path=section_path,
            text=text,
            text_as_html=text_as_html,
        )

        document_element_read.additional_properties = d
        return document_element_read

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
