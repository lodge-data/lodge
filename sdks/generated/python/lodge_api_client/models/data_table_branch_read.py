from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="DataTableBranchRead")


@_attrs_define
class DataTableBranchRead:
    """API read shape. ``tenant_id`` dropped (scoping concern only).

    Attributes:
        created_at (datetime.datetime):
        datatable_id (UUID):
        description (None | str):
        head_transaction_id (None | UUID):
        id (UUID):
        is_default (bool):
        name (str):
        updated_at (datetime.datetime):
        archived_at (datetime.datetime | None | Unset):
    """

    created_at: datetime.datetime
    datatable_id: UUID
    description: None | str
    head_transaction_id: None | UUID
    id: UUID
    is_default: bool
    name: str
    updated_at: datetime.datetime
    archived_at: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        created_at = self.created_at.isoformat()

        datatable_id = str(self.datatable_id)

        description: None | str
        description = self.description

        head_transaction_id: None | str
        if isinstance(self.head_transaction_id, UUID):
            head_transaction_id = str(self.head_transaction_id)
        else:
            head_transaction_id = self.head_transaction_id

        id = str(self.id)

        is_default = self.is_default

        name = self.name

        updated_at = self.updated_at.isoformat()

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "datatable_id": datatable_id,
                "description": description,
                "head_transaction_id": head_transaction_id,
                "id": id,
                "is_default": is_default,
                "name": name,
                "updated_at": updated_at,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        datatable_id = UUID(d.pop("datatable_id"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        def _parse_head_transaction_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                head_transaction_id_type_0 = UUID(data)

                return head_transaction_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        head_transaction_id = _parse_head_transaction_id(d.pop("head_transaction_id"))

        id = UUID(d.pop("id"))

        is_default = d.pop("is_default")

        name = d.pop("name")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_archived_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        archived_at = _parse_archived_at(d.pop("archived_at", UNSET))

        data_table_branch_read = cls(
            created_at=created_at,
            datatable_id=datatable_id,
            description=description,
            head_transaction_id=head_transaction_id,
            id=id,
            is_default=is_default,
            name=name,
            updated_at=updated_at,
            archived_at=archived_at,
        )

        data_table_branch_read.additional_properties = d
        return data_table_branch_read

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
