from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.page_element_read import PageElementRead


T = TypeVar("T", bound="DocumentPageRead")


@_attrs_define
class DocumentPageRead:
    """
    Attributes:
        char_count (int):
        document_id (UUID):
        elements (list[PageElementRead]):
        page_number (int):
        text (str):
    """

    char_count: int
    document_id: UUID
    elements: list[PageElementRead]
    page_number: int
    text: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        char_count = self.char_count

        document_id = str(self.document_id)

        elements = []
        for elements_item_data in self.elements:
            elements_item = elements_item_data.to_dict()
            elements.append(elements_item)

        page_number = self.page_number

        text = self.text

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "char_count": char_count,
                "document_id": document_id,
                "elements": elements,
                "page_number": page_number,
                "text": text,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.page_element_read import PageElementRead  # noqa: PLC0415

        d = dict(src_dict)
        char_count = d.pop("char_count")

        document_id = UUID(d.pop("document_id"))

        elements = []
        _elements = d.pop("elements")
        for elements_item_data in _elements:
            elements_item = PageElementRead.from_dict(elements_item_data)

            elements.append(elements_item)

        page_number = d.pop("page_number")

        text = d.pop("text")

        document_page_read = cls(
            char_count=char_count,
            document_id=document_id,
            elements=elements,
            page_number=page_number,
            text=text,
        )

        document_page_read.additional_properties = d
        return document_page_read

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
