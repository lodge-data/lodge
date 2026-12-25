from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="TableDerivationSourceOut")


@_attrs_define
class TableDerivationSourceOut:
    """
    Attributes:
        edge_id (UUID):
        id (UUID):
        kind (str):
        method (None | str):
        page_number (int | None):
    """

    edge_id: UUID
    id: UUID
    kind: str
    method: None | str
    page_number: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        edge_id = str(self.edge_id)

        id = str(self.id)

        kind = self.kind

        method: None | str
        method = self.method

        page_number: int | None
        page_number = self.page_number

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "edge_id": edge_id,
                "id": id,
                "kind": kind,
                "method": method,
                "page_number": page_number,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        edge_id = UUID(d.pop("edge_id"))

        id = UUID(d.pop("id"))

        kind = d.pop("kind")

        def _parse_method(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        method = _parse_method(d.pop("method"))

        def _parse_page_number(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        page_number = _parse_page_number(d.pop("page_number"))

        table_derivation_source_out = cls(
            edge_id=edge_id,
            id=id,
            kind=kind,
            method=method,
            page_number=page_number,
        )

        table_derivation_source_out.additional_properties = d
        return table_derivation_source_out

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
