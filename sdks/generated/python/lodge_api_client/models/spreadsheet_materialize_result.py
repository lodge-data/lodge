from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.spreadsheet_materialize_result_columns_item import SpreadsheetMaterializeResultColumnsItem


T = TypeVar("T", bound="SpreadsheetMaterializeResult")


@_attrs_define
class SpreadsheetMaterializeResult:
    """The DataTable transaction a workbook was committed to.

    Attributes:
        columns (list[SpreadsheetMaterializeResultColumnsItem]): Committed column schema entries.
        datatable_id (UUID):
        key_columns (list[str] | None):
        mode (str):
        row_count (int):
        transaction_id (None | UUID):
    """

    columns: list[SpreadsheetMaterializeResultColumnsItem]
    datatable_id: UUID
    key_columns: list[str] | None
    mode: str
    row_count: int
    transaction_id: None | UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        columns = []
        for columns_item_data in self.columns:
            columns_item = columns_item_data.to_dict()
            columns.append(columns_item)

        datatable_id = str(self.datatable_id)

        key_columns: list[str] | None
        if isinstance(self.key_columns, list):
            key_columns = self.key_columns

        else:
            key_columns = self.key_columns

        mode = self.mode

        row_count = self.row_count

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
                "datatable_id": datatable_id,
                "key_columns": key_columns,
                "mode": mode,
                "row_count": row_count,
                "transaction_id": transaction_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.spreadsheet_materialize_result_columns_item import SpreadsheetMaterializeResultColumnsItem  # noqa: PLC0415

        d = dict(src_dict)
        columns = []
        _columns = d.pop("columns")
        for columns_item_data in _columns:
            columns_item = SpreadsheetMaterializeResultColumnsItem.from_dict(columns_item_data)

            columns.append(columns_item)

        datatable_id = UUID(d.pop("datatable_id"))

        def _parse_key_columns(data: object) -> list[str] | None:
            if data is None:
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                key_columns_type_0 = cast(list[str], data)

                return key_columns_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None, data)

        key_columns = _parse_key_columns(d.pop("key_columns"))

        mode = d.pop("mode")

        row_count = d.pop("row_count")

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

        spreadsheet_materialize_result = cls(
            columns=columns,
            datatable_id=datatable_id,
            key_columns=key_columns,
            mode=mode,
            row_count=row_count,
            transaction_id=transaction_id,
        )

        spreadsheet_materialize_result.additional_properties = d
        return spreadsheet_materialize_result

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
