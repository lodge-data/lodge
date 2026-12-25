from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.table_preview_rows_item import TablePreviewRowsItem


T = TypeVar("T", bound="TablePreview")


@_attrs_define
class TablePreview:
    """One page of rows read from the table's live or requested transaction.

    Attributes:
        columns (list[str]):
        has_more (bool):
        offset (int):
        rows (list[TablePreviewRowsItem]): Cell values keyed by column name.
        source (str): Which storage tier served the read.
        table (str):
        total_rows (int):
        transaction_id (None | UUID):
    """

    columns: list[str]
    has_more: bool
    offset: int
    rows: list[TablePreviewRowsItem]
    source: str
    table: str
    total_rows: int
    transaction_id: None | UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        columns = self.columns

        has_more = self.has_more

        offset = self.offset

        rows = []
        for rows_item_data in self.rows:
            rows_item = rows_item_data.to_dict()
            rows.append(rows_item)

        source = self.source

        table = self.table

        total_rows = self.total_rows

        transaction_id: None | str
        if isinstance(self.transaction_id, UUID):
            transaction_id = str(self.transaction_id)
        else:
            transaction_id = self.transaction_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "columns": columns,
                "has_more": has_more,
                "offset": offset,
                "rows": rows,
                "source": source,
                "table": table,
                "total_rows": total_rows,
                "transaction_id": transaction_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.table_preview_rows_item import TablePreviewRowsItem  # noqa: PLC0415

        d = dict(src_dict)
        columns = cast(list[str], d.pop("columns"))

        has_more = d.pop("has_more")

        offset = d.pop("offset")

        rows = []
        _rows = d.pop("rows")
        for rows_item_data in _rows:
            rows_item = TablePreviewRowsItem.from_dict(rows_item_data)

            rows.append(rows_item)

        source = d.pop("source")

        table = d.pop("table")

        total_rows = d.pop("total_rows")

        def _parse_transaction_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                transaction_id_type_0 = UUID(data)

                return transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        transaction_id = _parse_transaction_id(d.pop("transaction_id"))

        table_preview = cls(
            columns=columns,
            has_more=has_more,
            offset=offset,
            rows=rows,
            source=source,
            table=table,
            total_rows=total_rows,
            transaction_id=transaction_id,
        )

        table_preview.additional_properties = d
        return table_preview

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
