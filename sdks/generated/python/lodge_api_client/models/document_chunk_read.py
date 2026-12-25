from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.document_chunk_read_metadata_json import DocumentChunkReadMetadataJson


T = TypeVar("T", bound="DocumentChunkRead")


@_attrs_define
class DocumentChunkRead:
    """
    Attributes:
        chunk_index (int):
        content (str):
        document_id (UUID):
        id (UUID):
        metadata_json (DocumentChunkReadMetadataJson):
        token_count (int):
    """

    chunk_index: int
    content: str
    document_id: UUID
    id: UUID
    metadata_json: DocumentChunkReadMetadataJson
    token_count: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        chunk_index = self.chunk_index

        content = self.content

        document_id = str(self.document_id)

        id = str(self.id)

        metadata_json = self.metadata_json.to_dict()

        token_count = self.token_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "chunk_index": chunk_index,
                "content": content,
                "document_id": document_id,
                "id": id,
                "metadata_json": metadata_json,
                "token_count": token_count,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_chunk_read_metadata_json import DocumentChunkReadMetadataJson  # noqa: PLC0415

        d = dict(src_dict)
        chunk_index = d.pop("chunk_index")

        content = d.pop("content")

        document_id = UUID(d.pop("document_id"))

        id = UUID(d.pop("id"))

        metadata_json = DocumentChunkReadMetadataJson.from_dict(d.pop("metadata_json"))

        token_count = d.pop("token_count")

        document_chunk_read = cls(
            chunk_index=chunk_index,
            content=content,
            document_id=document_id,
            id=id,
            metadata_json=metadata_json,
            token_count=token_count,
        )

        document_chunk_read.additional_properties = d
        return document_chunk_read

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
