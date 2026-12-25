from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="FilePromotedAssetRead")


@_attrs_define
class FilePromotedAssetRead:
    """One asset produced or reused by a file promotion.

    Attributes:
        id (UUID):
        kind (str):
        name (str):
        chunk_count (int | None | Unset):
        ingest_status (None | str | Unset):
        row_count (int | None | Unset):
        sheet_name (None | str | Unset):
    """

    id: UUID
    kind: str
    name: str
    chunk_count: int | None | Unset = UNSET
    ingest_status: None | str | Unset = UNSET
    row_count: int | None | Unset = UNSET
    sheet_name: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        kind = self.kind

        name = self.name

        chunk_count: int | None | Unset
        if isinstance(self.chunk_count, Unset):
            chunk_count = UNSET
        else:
            chunk_count = self.chunk_count

        ingest_status: None | str | Unset
        if isinstance(self.ingest_status, Unset):
            ingest_status = UNSET
        else:
            ingest_status = self.ingest_status

        row_count: int | None | Unset
        if isinstance(self.row_count, Unset):
            row_count = UNSET
        else:
            row_count = self.row_count

        sheet_name: None | str | Unset
        if isinstance(self.sheet_name, Unset):
            sheet_name = UNSET
        else:
            sheet_name = self.sheet_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "kind": kind,
                "name": name,
            }
        )
        if chunk_count is not UNSET:
            field_dict["chunk_count"] = chunk_count
        if ingest_status is not UNSET:
            field_dict["ingest_status"] = ingest_status
        if row_count is not UNSET:
            field_dict["row_count"] = row_count
        if sheet_name is not UNSET:
            field_dict["sheet_name"] = sheet_name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        kind = d.pop("kind")

        name = d.pop("name")

        def _parse_chunk_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        chunk_count = _parse_chunk_count(d.pop("chunk_count", UNSET))

        def _parse_ingest_status(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        ingest_status = _parse_ingest_status(d.pop("ingest_status", UNSET))

        def _parse_row_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        row_count = _parse_row_count(d.pop("row_count", UNSET))

        def _parse_sheet_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        sheet_name = _parse_sheet_name(d.pop("sheet_name", UNSET))

        file_promoted_asset_read = cls(
            id=id,
            kind=kind,
            name=name,
            chunk_count=chunk_count,
            ingest_status=ingest_status,
            row_count=row_count,
            sheet_name=sheet_name,
        )

        file_promoted_asset_read.additional_properties = d
        return file_promoted_asset_read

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
