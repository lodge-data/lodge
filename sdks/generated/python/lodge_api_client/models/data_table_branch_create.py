from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="DataTableBranchCreate")


@_attrs_define
class DataTableBranchCreate:
    """POST body for ``/tables/{datatable_id}/branches``.

    ``from_transaction_id`` is optional — when omitted, the new
    branch starts at the current default branch's head, which is
    the most common "branch off main" intent. Specifying a
    transaction id supports historical branches (branch from any
    past commit).

        Attributes:
            name (str):
            description (None | str | Unset):
            from_transaction_id (None | Unset | UUID):
    """

    name: str
    description: None | str | Unset = UNSET
    from_transaction_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        from_transaction_id: None | str | Unset
        if isinstance(self.from_transaction_id, Unset):
            from_transaction_id = UNSET
        elif isinstance(self.from_transaction_id, UUID):
            from_transaction_id = str(self.from_transaction_id)
        else:
            from_transaction_id = self.from_transaction_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if from_transaction_id is not UNSET:
            field_dict["from_transaction_id"] = from_transaction_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        name = d.pop("name")

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_from_transaction_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                from_transaction_id_type_0 = UUID(data)

                return from_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        from_transaction_id = _parse_from_transaction_id(d.pop("from_transaction_id", UNSET))

        data_table_branch_create = cls(
            name=name,
            description=description,
            from_transaction_id=from_transaction_id,
        )

        data_table_branch_create.additional_properties = d
        return data_table_branch_create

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
