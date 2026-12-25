from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.function_dry_run_output_rows_type_0_item import FunctionDryRunOutputRowsType0Item


T = TypeVar("T", bound="FunctionDryRunOutput")


@_attrs_define
class FunctionDryRunOutput:
    """One output the function emitted; the remaining keys are function-authored.

    Attributes:
        asset_kind (str):
        rows (list[FunctionDryRunOutputRowsType0Item] | None | Unset):
    """

    asset_kind: str
    rows: list[FunctionDryRunOutputRowsType0Item] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_kind = self.asset_kind

        rows: list[dict[str, Any]] | None | Unset
        if isinstance(self.rows, Unset):
            rows = UNSET
        elif isinstance(self.rows, list):
            rows = []
            for rows_type_0_item_data in self.rows:
                rows_type_0_item = rows_type_0_item_data.to_dict()
                rows.append(rows_type_0_item)

        else:
            rows = self.rows

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_kind": asset_kind,
            }
        )
        if rows is not UNSET:
            field_dict["rows"] = rows

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.function_dry_run_output_rows_type_0_item import FunctionDryRunOutputRowsType0Item  # noqa: PLC0415

        d = dict(src_dict)
        asset_kind = d.pop("asset_kind")

        def _parse_rows(data: object) -> list[FunctionDryRunOutputRowsType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                rows_type_0 = []
                _rows_type_0 = data
                for rows_type_0_item_data in _rows_type_0:
                    rows_type_0_item = FunctionDryRunOutputRowsType0Item.from_dict(rows_type_0_item_data)

                    rows_type_0.append(rows_type_0_item)

                return rows_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[FunctionDryRunOutputRowsType0Item] | None | Unset, data)

        rows = _parse_rows(d.pop("rows", UNSET))

        function_dry_run_output = cls(
            asset_kind=asset_kind,
            rows=rows,
        )

        function_dry_run_output.additional_properties = d
        return function_dry_run_output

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
