from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.document_citation_read_verification import DocumentCitationReadVerification


T = TypeVar("T", bound="DocumentCitationRead")


@_attrs_define
class DocumentCitationRead:
    """
    Attributes:
        chunk_id (None | UUID):
        document_id (UUID):
        document_title (str):
        page_number (int):
        quote (str):
        verification (DocumentCitationReadVerification):
    """

    chunk_id: None | UUID
    document_id: UUID
    document_title: str
    page_number: int
    quote: str
    verification: DocumentCitationReadVerification
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        chunk_id: None | str
        if isinstance(self.chunk_id, UUID):
            chunk_id = str(self.chunk_id)
        else:
            chunk_id = self.chunk_id

        document_id = str(self.document_id)

        document_title = self.document_title

        page_number = self.page_number

        quote = self.quote

        verification = self.verification.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "chunk_id": chunk_id,
                "document_id": document_id,
                "document_title": document_title,
                "page_number": page_number,
                "quote": quote,
                "verification": verification,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_citation_read_verification import DocumentCitationReadVerification  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_chunk_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                chunk_id_type_0 = UUID(data)

                return chunk_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        chunk_id = _parse_chunk_id(d.pop("chunk_id"))

        document_id = UUID(d.pop("document_id"))

        document_title = d.pop("document_title")

        page_number = d.pop("page_number")

        quote = d.pop("quote")

        verification = DocumentCitationReadVerification.from_dict(d.pop("verification"))

        document_citation_read = cls(
            chunk_id=chunk_id,
            document_id=document_id,
            document_title=document_title,
            page_number=page_number,
            quote=quote,
            verification=verification,
        )

        document_citation_read.additional_properties = d
        return document_citation_read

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
