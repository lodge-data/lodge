from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="EntityPropertyDocumentEvidence")


@_attrs_define
class EntityPropertyDocumentEvidence:
    """
    Attributes:
        document_id (UUID): The document the value is read from, in the entity's project.
        page_number (int): The 1-based page the quote is on.
        quote (str): The exact words on that page that state the value.
        value (Any): The value the document states. A flat value, or for a property that changes over time one dated
            value: {"value": ..., "valid_from": "...", "valid_to": "..."}.
        chunk_id (None | Unset | UUID): The chunk holding the quote, when known. Without it the chunk is found from the
            page elements the quote matched.
        corrects (bool | Unset): True when the new value fixes a mistake in a different value the entity holds. A fact
            that changed over time is written dated instead. Default: False.
    """

    document_id: UUID
    page_number: int
    quote: str
    value: Any
    chunk_id: None | Unset | UUID = UNSET
    corrects: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        document_id = str(self.document_id)

        page_number = self.page_number

        quote = self.quote

        value = self.value

        chunk_id: None | str | Unset
        if isinstance(self.chunk_id, Unset):
            chunk_id = UNSET
        elif isinstance(self.chunk_id, UUID):
            chunk_id = str(self.chunk_id)
        else:
            chunk_id = self.chunk_id

        corrects = self.corrects

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "document_id": document_id,
                "page_number": page_number,
                "quote": quote,
                "value": value,
            }
        )
        if chunk_id is not UNSET:
            field_dict["chunk_id"] = chunk_id
        if corrects is not UNSET:
            field_dict["corrects"] = corrects

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        document_id = UUID(d.pop("document_id"))

        page_number = d.pop("page_number")

        quote = d.pop("quote")

        value = d.pop("value")

        def _parse_chunk_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                chunk_id_type_0 = UUID(data)

                return chunk_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        chunk_id = _parse_chunk_id(d.pop("chunk_id", UNSET))

        corrects = d.pop("corrects", UNSET)

        entity_property_document_evidence = cls(
            document_id=document_id,
            page_number=page_number,
            quote=quote,
            value=value,
            chunk_id=chunk_id,
            corrects=corrects,
        )

        entity_property_document_evidence.additional_properties = d
        return entity_property_document_evidence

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
