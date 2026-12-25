from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.table_derivation_source_out import TableDerivationSourceOut


T = TypeVar("T", bound="TableDerivationOut")


@_attrs_define
class TableDerivationOut:
    """
    Attributes:
        sources (list[TableDerivationSourceOut]):
        table_id (UUID):
        withheld_count (int): Sources recorded on the table that the caller may not read.
    """

    sources: list[TableDerivationSourceOut]
    table_id: UUID
    withheld_count: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        sources = []
        for sources_item_data in self.sources:
            sources_item = sources_item_data.to_dict()
            sources.append(sources_item)

        table_id = str(self.table_id)

        withheld_count = self.withheld_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "sources": sources,
                "table_id": table_id,
                "withheld_count": withheld_count,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.table_derivation_source_out import TableDerivationSourceOut  # noqa: PLC0415

        d = dict(src_dict)
        sources = []
        _sources = d.pop("sources")
        for sources_item_data in _sources:
            sources_item = TableDerivationSourceOut.from_dict(sources_item_data)

            sources.append(sources_item)

        table_id = UUID(d.pop("table_id"))

        withheld_count = d.pop("withheld_count")

        table_derivation_out = cls(
            sources=sources,
            table_id=table_id,
            withheld_count=withheld_count,
        )

        table_derivation_out.additional_properties = d
        return table_derivation_out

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
