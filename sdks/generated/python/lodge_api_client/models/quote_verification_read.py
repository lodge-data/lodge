from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.quote_verification_read_match_type_0 import QuoteVerificationReadMatchType0


T = TypeVar("T", bound="QuoteVerificationRead")


@_attrs_define
class QuoteVerificationRead:
    """
    Attributes:
        chunk_id (None | UUID):
        chunk_index (int | None):
        detail (None | str):
        document_id (UUID):
        found_on_pages (list[int]):
        match (None | QuoteVerificationReadMatchType0):
        page_number (int | None):
        search_truncated (bool):
        status (str):
        verified (bool):
    """

    chunk_id: None | UUID
    chunk_index: int | None
    detail: None | str
    document_id: UUID
    found_on_pages: list[int]
    match: None | QuoteVerificationReadMatchType0
    page_number: int | None
    search_truncated: bool
    status: str
    verified: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.quote_verification_read_match_type_0 import QuoteVerificationReadMatchType0  # noqa: PLC0415

        chunk_id: None | str
        if isinstance(self.chunk_id, UUID):
            chunk_id = str(self.chunk_id)
        else:
            chunk_id = self.chunk_id

        chunk_index: int | None
        chunk_index = self.chunk_index

        detail: None | str
        detail = self.detail

        document_id = str(self.document_id)

        found_on_pages = self.found_on_pages

        match: dict[str, Any] | None
        if isinstance(self.match, QuoteVerificationReadMatchType0):
            match = self.match.to_dict()
        else:
            match = self.match

        page_number: int | None
        page_number = self.page_number

        search_truncated = self.search_truncated

        status = self.status

        verified = self.verified

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "chunk_id": chunk_id,
                "chunk_index": chunk_index,
                "detail": detail,
                "document_id": document_id,
                "found_on_pages": found_on_pages,
                "match": match,
                "page_number": page_number,
                "search_truncated": search_truncated,
                "status": status,
                "verified": verified,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.quote_verification_read_match_type_0 import QuoteVerificationReadMatchType0  # noqa: PLC0415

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

        def _parse_chunk_index(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        chunk_index = _parse_chunk_index(d.pop("chunk_index"))

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        document_id = UUID(d.pop("document_id"))

        found_on_pages = cast(list[int], d.pop("found_on_pages"))

        def _parse_match(data: object) -> None | QuoteVerificationReadMatchType0:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                match_type_0 = QuoteVerificationReadMatchType0.from_dict(data)

                return match_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | QuoteVerificationReadMatchType0, data)

        match = _parse_match(d.pop("match"))

        def _parse_page_number(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        page_number = _parse_page_number(d.pop("page_number"))

        search_truncated = d.pop("search_truncated")

        status = d.pop("status")

        verified = d.pop("verified")

        quote_verification_read = cls(
            chunk_id=chunk_id,
            chunk_index=chunk_index,
            detail=detail,
            document_id=document_id,
            found_on_pages=found_on_pages,
            match=match,
            page_number=page_number,
            search_truncated=search_truncated,
            status=status,
            verified=verified,
        )

        quote_verification_read.additional_properties = d
        return quote_verification_read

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
